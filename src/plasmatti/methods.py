"""Method tables and the bundled method library: preference order and limits of each wavelength."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import copy
import csv
import io
import json
import os
import math
import re

from . import resources
from . import tables
from . import core


# --------------------------------------------------------------------------
# Method tables and the bundled library
# --------------------------------------------------------------------------

def parse_method_workbook(path):
    """Use only the first mg/L + mg/kg block of the method's Results order sheet.
    Many files contain a SECOND full-universe template sheet; it must not
    overwrite the actual method. Legacy view-unspecified tables are skipped.
    Returns channels in the sheet's column order (the report order).
    """
    sheets = tables.read_workbook(path)
    sh = next((s for s in sheets if importers.normalized_name(s.name) == 'results order'), sheets[0])
    wave_row = None
    for r in range(min(sh.nrows, 25)):
        if sum(bool(importers.WAVE_PATTERN.fullmatch(str(v))) for v in sh.row(r)):
            wave_row = r
            break
    if wave_row is None:
        raise ValueError('Method lacks explicit axial/radial wavelength labels; no view was inferred.')
    li = ki = None
    kind = 'DL'
    for r in range(wave_row + 1, min(sh.nrows, wave_row + 6)):
        label = ' '.join(str(x) for x in sh.row(r)[:3])
        if re.search(r'(?:LOQ|LOD|DL).*mg\s*/\s*l', label, re.I):
            li = r
            kind = re.search(r'LOQ|LOD|DL', label, re.I)[0].upper()
        if re.search(r'mg\s*/\s*kg', label, re.I):
            ki = r
    if li is None:
        raise ValueError('Method mg/L reporting-limit row not found.')
    out = {}
    sha = core.checksum(str(path))
    for c, v in enumerate(sh.row(wave_row)):
        match = importers.WAVE_PATTERN.fullmatch(str(v))
        if not match:
            continue
        element = str(sh.cell(wave_row + 1, c)).strip()
        if not re.fullmatch(r'[A-Z][a-z]?', element):
            continue
        ch = importers.canonical_channel(element + ' ' + str(v), allow_unknown=False)
        rank = importers.optional_number(sh.cell(wave_row - 1, c))
        cfg = core.ChannelSetting(ch, preference_order=int(rank) if rank is not None and rank == int(rank) and rank > 0 else None,
                             dl_mg_l=importers.optional_number(sh.cell(li, c)), dl_mg_kg=importers.optional_number(sh.cell(ki, c)) if ki is not None else None,
                             limit_kind=kind, limit_source=f'{Path(path).name} | {sh.name} | row {li + 1}, column {c + 1}',
                             limit_source_sha256=sha)
        out[ch] = cfg
    if not out:
        raise ValueError('No complete analytical channels found in method.')
    return out


def parse_method_csv(path):
    """Plasmatti's portable method CSV (channel, preference_order, dl_mg_l, dl_mg_kg, limit_kind)."""
    imported = {}
    sha = core.checksum(str(path))
    reader = csv.DictReader(io.StringIO(importers.decode_file(path)))
    if not reader.fieldnames or 'channel' not in reader.fieldnames:
        raise ValueError('Method CSV must contain a channel column.')
    for index, row in enumerate(reader, 2):
        ch = importers.canonical_channel(str(row.get('channel', '')).strip(), allow_unknown=False)
        if ch in imported:
            raise ValueError(f'Method CSV row {index}: duplicate channel {ch}.')
        pref = importers.optional_number(row.get('preference_order'), decimal='dot')
        if str(row.get('preference_order') or '').strip() and (pref is None or pref < 1 or pref != int(pref)):
            raise ValueError(f'Method CSV row {index}: preference must be a positive integer.')
        values = {}
        for key in ('dl_mg_l', 'dl_mg_kg'):
            text = str(row.get(key) or '').strip()
            values[key] = importers.number(text, decimal='dot') if text else None
        kind = (str(row.get('limit_kind') or '').strip() or 'DL').upper()
        if kind not in ('LOQ', 'LOD', 'DL'):
            raise ValueError(f'Method CSV row {index}: limit kind must be LOQ, LOD or DL.')
        imported[ch] = core.ChannelSetting(ch, preference_order=int(pref) if pref is not None else None,
                                      dl_mg_l=values['dl_mg_l'], dl_mg_kg=values['dl_mg_kg'], limit_kind=kind,
                                      limit_source=f'{Path(path).name} | row {index}', limit_source_sha256=sha)
    if not imported:
        raise ValueError('Method CSV contains no channels.')
    return imported


def read_method_file(path):
    """Read a method table from an XLS, XLSX or CSV file."""
    if Path(path).suffix.lower() in ('.xls', '.xlsx'):
        return parse_method_workbook(path)
    return parse_method_csv(path)


OWN_TABLE_NAME = core.OWN_TABLE_NAME


def own_library_file():
    """Where a laboratory keeps its own method library: the file named by the environment variable
    PLASMATTI_LIBRARY, or method_library.json in Plasmatti's settings folder (beside the saved export layouts)."""
    env = os.environ.get('PLASMATTI_LIBRARY', '').strip()
    if env:
        return Path(env).expanduser()
    base = os.environ.get('APPDATA') or os.environ.get('XDG_CONFIG_HOME') or str(Path.home() / '.config')
    return Path(base) / 'Plasmatti' / 'method_library.json'


def bundled_library():
    """The library that comes with Plasmatti: one limit table with example values (see its notice)."""
    return json.loads(resources.data_file('method_library.json').decode('utf-8'))


def load_library(path=None):
    """The method library. Without `path`: the laboratory's own library file when it exists (own_library_file),
    otherwise the built-in one. With `path`: that JSON file (empty when it does not exist)."""
    if not path:
        own = own_library_file()
        if not own.is_file():
            return dict(bundled_library(), example_table=True)
        try:
            lib = json.loads(own.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise ValueError(f'The method library {own} cannot be read ({exc}). Correct or remove the file.') from exc
        lib['library_file'] = str(own)
        master = master_record(lib)
        if master is not None:
            master.setdefault('table_name', OWN_TABLE_NAME)
        return lib
    path = Path(path)
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'methods': [], 'standard_groups': []}


def library_of_table(table_path, *, name=OWN_TABLE_NAME):
    """A method library with one limit table of the user (XLS, XLSX or CSV; see read_method_file)."""
    channels = read_method_file(table_path)
    rows = []
    for ch, cfg in sorted(channels.items()):
        rows.append({'channel': ch, 'preference_order': cfg.preference_order, 'dl_mg_l': cfg.dl_mg_l,
                     'dl_mg_kg': cfg.dl_mg_kg, 'manual_select': False, 'enabled': True, 'limit_kind': cfg.limit_kind,
                     'limit_source': f'{name} | ' + (cfg.limit_source.split(' | ', 1)[1] if ' | ' in cfg.limit_source else ''),
                     'limit_source_sha256': cfg.limit_source_sha256})
    return {'schema_version': 1, 'origin': f'Made with Plasmatti from {Path(table_path).name}',
            'notice': 'The laboratory\'s own limit table.', 'master_id': name,
            'methods': [{'id': name, 'label': name, 'table_name': name, 'source': Path(table_path).name,
                         'sha256': core.checksum(str(table_path)), 'issues': [], 'channels': rows}],
            'standard_groups': []}


def make_library(table_path, out_path=None, *, name=OWN_TABLE_NAME):
    """Write a laboratory's own method library from a limit table (XLS, XLSX or CSV; see read_method_file).
    The table then gives the preference order and the limits for every run. Returns the path written; an
    existing file is not replaced."""
    out = Path(out_path) if out_path else own_library_file()
    if out.exists():
        raise FileExistsError(f'{out} exists already; move or remove it first.')
    lib = library_of_table(table_path, name=name)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(lib, ensure_ascii=False, indent=1), encoding='utf-8')
    return out


def method_elements(entry):
    """Sorted element symbols covered by a library method (from its channel table)."""
    return sorted({str(c['channel']).split()[0] for c in entry.get('channels', [])})


def describe_method(label, library=None, limit=6):
    """Name plus what the method covers, e.g. 'Method 48 - 1 (35 elements: Ag, Al, As, B, Ba, Be and 29 more)'.

    Method names are free text chosen by each laboratory, so the name alone says
    little. Labels that already list their elements are returned unchanged.
    Unknown labels are returned unchanged (nothing is guessed).
    """
    library = library if library is not None else load_library()
    key = method_key(label)
    entry = next((m for m in library.get('methods', []) if method_key(m['label']) == key), None)
    if not entry:
        return label
    elements = method_elements(entry)
    if not elements or {x.lower() for x in re.split(r'\s*\+\s*', label)} == {e.lower() for e in elements}:
        return label
    shown = ', '.join(elements[:limit]) + (f' and {len(elements) - limit} more' if len(elements) > limit else '')
    return f'{label} ({len(elements)} element{"" if len(elements) == 1 else "s"}: {shown})'


def method_key(text):
    """A key for comparing method names: "Method 14 - 2" and "method 14.2" give "method 14-2"."""
    text = importers.normalized_name(text)
    m = re.search(r'method\s*(\d+)\s*[-.]\s*(\d+)', text)
    if m:
        return f'method {int(m[1])}-{int(m[2])}'
    return re.sub(r'\s+', '', text)


def _validate_method_channels(channels):
    problems = []
    for ch, cfg in channels.items():
        if cfg.channel != ch:
            problems.append(f'{ch}: inconsistent channel key.')
        for label, value in (('mg/L limit', cfg.dl_mg_l), ('mg/kg limit', cfg.dl_mg_kg)):
            if value is not None and (not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0):
                problems.append(f'{ch}: {label} must be a finite positive number.')
        if cfg.preference_order is not None and (int(cfg.preference_order) != cfg.preference_order or cfg.preference_order < 1):
            problems.append(f'{ch}: preference must be a positive integer.')
        if cfg.limit_kind not in ('LOQ', 'LOD', 'DL'):
            problems.append(f'{ch}: limit kind must be LOQ, LOD or DL.')
    return problems


def replace_channel_settings(current, imported, *, method_label='', keep_manual=False):
    """Return a NEW complete channel dictionary for the measured channels.

    Every measured channel defined by the method receives the method's values.
    Every measured channel the method does not define is reset to an explicit
    unresolved state (no preference, no limit) -- never left with a previous
    method's values. Manual channel choices are retained only when
    ``keep_manual`` (same method re-applied).
    """
    problems = _validate_method_channels(imported)
    if problems:
        raise ValueError('Method table is invalid; nothing was changed:\n' + '\n'.join(problems[:20]))
    matched = [ch for ch in current if ch in imported]
    if not matched:
        raise ValueError('No analytical channels in this method match the imported run; nothing was changed.')
    new = {}
    for ch, old in current.items():
        if ch in imported:
            cfg = copy.deepcopy(imported[ch])
        else:
            cfg = core.ChannelSetting(ch, limit_source=f'Not defined by method {method_label}'.strip())
        cfg.manual_select = bool(old.manual_select) if keep_manual else False
        cfg.enabled = bool(old.enabled) if keep_manual else True
        new[ch] = cfg
    return new, matched


def _method_identity(project):
    rec = project.method_recognition or {}
    return (project.settings.method or '', rec.get('sha256', '') or rec.get('source', ''))


def replace_method(project, imported_channels, *, label, source='', sha256='', status='MANUAL_SELECTED',
                   message='', issues=(), evidence=(), element_order=None):
    """Transactional complete method replacement on ``project``.

    The new channel table is validated and built completely before anything is
    committed. On a change of method, manual channel overrides, disabled
    channels and recorded low/high regime decisions are cleared (they were
    made against another preference/limit table) and the clearing is recorded.
    Returns a summary dict. Raises ValueError without changing the project.
    """
    same = (label, sha256 or source) == _method_identity(project) and bool(label)
    new_channels, matched = replace_channel_settings(project.channels, imported_channels,
                                                     method_label=label, keep_manual=same)
    cleared = {'manual_channels': 0, 'disabled_channels': 0, 'regime_decisions': 0}
    if not same:
        cleared['manual_channels'] = sum(1 for c in project.channels.values() if c.manual_select)
        cleared['disabled_channels'] = sum(1 for c in project.channels.values() if not c.enabled)
        cleared['regime_decisions'] = sum(len(a.standard_overrides) for a in project.assignments.values())
    unmatched = sorted(set(project.channels) - set(imported_channels))
    notes = []
    for issue in issues:
        notes.append('Method source issue: ' + issue)
    if unmatched:
        notes.append(f'Method {label} does not define these measured channels: ' + ', '.join(unmatched)
                     + '. They have no preference order or reporting limit; nothing was inferred.')
    if any(cleared.values()):
        notes.append('Method change cleared earlier analyst choices made for another method: '
                     f'{cleared["manual_channels"]} manual channel override(s), {cleared["disabled_channels"]} '
                     f'disabled channel(s), {cleared["regime_decisions"]} low/high regime decision(s).')
    notes.append(f'Method: {label} ({source}); historical reference table, not an instrument recalibration.')
    order = list(element_order) if element_order else []
    if not order:
        for ch in imported_channels:
            el = ch.split()[0]
            if el not in order:
                order.append(el)
    # ---- commit (no exceptions past this point) ----
    pass
    project.channels = new_channels
    if not same:
        for a in project.assignments.values():
            a.standard_overrides = {}
    project.settings.method = label
    project.method_notes = notes
    project.method_element_order = order
    project.method_recognition = dict(project.method_recognition or {})
    project.method_recognition.update(status=status, label=label, source=source, sha256=sha256,
                                      message=message or project.method_recognition.get('message', ''),
                                      unmatched_channels=unmatched)
    if evidence:
        project.method_recognition['evidence'] = list(evidence)
    project.decision_log.append({'action': 'method_applied', 'time': core.utc_now(), 'method': label,
                                 'source': source, 'status': status, 'matched_channels': len(matched),
                                 'unmatched_channels': unmatched, 'cleared': cleared})
    return {'matched': len(matched), 'unmatched': unmatched, 'cleared': cleared}


def library_channels(record):
    """The wavelength settings of a method-library record, keyed by wavelength name."""
    out = {}
    for data in record['channels']:
        cfg = core.ChannelSetting(**data)
        out[cfg.channel] = cfg
    return out


def apply_method(project, record, *, status='MANUAL_SELECTED', message='Analytical method explicitly selected.',
                 evidence=()):
    """Apply a bundled library snapshot as a complete replacement. Returns matched count."""
    summary = replace_method(project, library_channels(record), label=record.get('label', record.get('source', '')),
                             source=record.get('source', ''), sha256=record.get('sha256', ''), status=status,
                             message=message, issues=record.get('issues', []), evidence=evidence,
                             element_order=None)
    return summary['matched']


WAVELENGTH_TOLERANCE_NM = 0.01   # the analyst may move a peak by a few thousandths of a nm in the instrument software


def master_record(lib=None):
    """The record of the built-in limit table in the method library, or None."""
    lib = lib if lib is not None else load_library()
    mid = lib.get('master_id')
    return next((m for m in lib.get('methods', []) if m.get('id') == mid), None) if mid else None


def master_channels(measured, record, tol=WAVELENGTH_TOLERANCE_NM):
    """Settings for the measured channels from the master table. A measured line matches a master
    line of the same element and view whose wavelength differs by at most `tol` nm."""
    table = library_channels(record)
    by_key = defaultdict(list)
    for ch, cfg in table.items():
        el, wl, view = core.split_channel(ch)
        by_key[(el, view)].append((float(wl), cfg))
    out = {}
    for ch in measured:
        el, wl, view = core.split_channel(ch)
        if not view.startswith('unknown'):
            view = view.split(' (line ')[0]        # the same line and view with another internal standard has the same limit
        try:
            wl = float(wl)
        except ValueError:
            continue
        near = sorted((abs(w - wl), w, cfg) for w, cfg in by_key.get((el, view), []) if abs(w - wl) <= tol + 1e-9)
        if not near:
            continue
        _, w, cfg = near[0]
        new = copy.deepcopy(cfg)
        new.channel = ch
        if abs(w - wl) > 1e-9:
            new.limit_source += f' | table line {el} {w:.3f} {view}, {abs(w - wl):.3f} nm from the measured {ch}'
        out[ch] = new
    return out


NO_LIMITS_NOTE = ('No limits were added, so Plasmatti cannot show which results are below the limit. The limits depend on the instrument and '
                  'the method. You can add your own limit table in Step 4.')


def limit_table_file(project):
    """The file name of the user's limit table that this session uses, or ''."""
    name = str((project.method_recognition or {}).get('table_file') or '')
    return name if Path(name).suffix else ''


def put_away_library():
    """Stop using the user's own library. It is renamed and not deleted, because it can contain more than the limits."""
    own = own_library_file()
    if own.is_file():
        name, n = f'{own.stem} (not used){own.suffix}', 1
        while (own.parent / name).exists():
            n += 1
            name = f'{own.stem} (not used {n}){own.suffix}'
        own.rename(own.parent / name)


def of_demo(project):
    """True for a demo, and for a run whose files are all files of the packaged demos (opened from the command line or
    from Python)."""
    sums = [str(x.get('sha256', '')) for x in project.source_manifest or []]
    return bool(project.demo or (sums and set(sums) <= resources.demo_checksums()))


def remove_example_limits(project):
    """Take the example limits out of a real run that an earlier version saved with them. Limits and preferences that
    the analyst typed or imported stay. Returns the number of wavelengths changed."""
    if of_demo(project):
        return 0
    changed = 0
    for cfg in project.channels.values():
        if (cfg.limit_source or '').split(' | ')[0] == core.MASTER_NAME:
            cfg.preference_order = cfg.dl_mg_l = cfg.dl_mg_kg = None
            cfg.limit_kind, cfg.limit_source, cfg.limit_source_sha256 = 'DL', '', ''
            changed += 1
    if changed:
        if project.settings.method == core.MASTER_NAME:
            project.settings.method = core.NO_LIMIT_TABLE
        project.method_recognition = dict(project.method_recognition or {}, source=core.NO_LIMIT_TABLE)
        project.method_notes = [NO_LIMITS_NOTE]
        project.decision_log.append({'action': 'example_limits_removed', 'time': core.utc_now(), 'wavelengths': changed})
    return changed


def has_limits(project):
    """True when at least one measured wavelength has a limit that this run can use."""
    solid = project.settings.sample_type == core.SOLID_CALIBRATED
    return any((c.dl_mg_kg if solid else c.dl_mg_l) is not None for c in project.channels.values())


def apply_no_table(project, outcome, method):
    """A real run without a limit table of the user: no preference order and no limits. The built-in table holds example
    values of one instrument, which are not valid for another one, so it is used only for the demos."""
    for cfg in project.channels.values():
        cfg.preference_order = cfg.dl_mg_l = cfg.dl_mg_kg = None
        cfg.limit_kind, cfg.limit_source, cfg.limit_source_sha256 = 'DL', '', ''
    name = (method or {}).get('label', '')
    project.settings.method = name or core.NO_LIMIT_TABLE
    project.method_element_order = sorted({core.split_channel(ch)[0] for ch in project.channels})
    project.method_recognition = dict(outcome or {})
    project.method_recognition.update(status='MASTER', label=project.settings.method, source=core.NO_LIMIT_TABLE,
                                      message='No limit table was given.', unmatched_channels=sorted(project.channels),
                                      method_name=name)
    project.method_notes = [NO_LIMITS_NOTE]
    project.decision_log.append({'action': 'no_limit_table', 'time': core.utc_now(), 'method': project.settings.method})


def apply_master(project, master, outcome, method):
    """Preference order and limits from the master table for every measured line.
    The method name (from the folder or file names, when present) is kept for the report only."""
    name = ''
    if method is not None and outcome.get('hints'):
        name = method.get('label', '')
    elif method is not None:
        name = method.get('label', '')
    table = master.get('table_name') or core.MASTER_NAME
    chans = master_channels(project.channels, master)
    if not chans:
        # None of the measured lines is in the table: the results are calculated without reporting limits, and each
        # element uses its line with the best standard agreement. Nothing is guessed.
        label = core.NO_LIMIT_TABLE
        for cfg in project.channels.values():       # also no limits of an earlier table
            cfg.preference_order = cfg.dl_mg_l = cfg.dl_mg_kg = None
            cfg.limit_kind, cfg.limit_source, cfg.limit_source_sha256 = 'DL', '', ''
        project.settings.method = label
        project.method_element_order = sorted({core.split_channel(ch)[0] for ch in project.channels})
        project.method_recognition = dict(outcome or {})
        project.method_recognition.update(status='MASTER', label=label, source=table,
                                          message=f'None of the measured lines is in the {table[0].lower() + table[1:]}.',
                                          unmatched_channels=sorted(project.channels))
        project.method_notes = ['None of the wavelengths in this session is in your limit table, so Plasmatti cannot show which results are '
                                'below the limit. You can add another table in Step 4.']
        project.decision_log.append({'action': 'no_limit_table', 'time': core.utc_now(), 'method': label})
        return
    label = name or (core.MASTER_NAME if table == core.MASTER_NAME else OWN_TABLE_NAME)
    for cfg in chans.values():               # the table's file name is not shown anywhere
        where = (cfg.limit_source or '').split(' | ', 1)
        cfg.limit_source = table + (' | ' + where[1] if len(where) > 1 and where[1] else '')
    evidence = list(outcome.get('evidence', []))
    replace_method(project, chans, label=label, source=table, sha256=master.get('sha256', ''),
                   status='MASTER', message=f'Preference order and limits from the {table[0].lower() + table[1:]} for every measured line.',
                   issues=[], evidence=evidence)
    project.method_notes = [n for n in project.method_notes if not n.startswith('Method: ')]
    project.method_notes.append(f'Preference order and limits: {table[0].lower() + table[1:]}'
                                + (f'; method name from the file names: {name}' if name else '') + '.')
    project.method_recognition['method_name'] = name
    project.method_recognition['table_file'] = master.get('source', '') if table != core.MASTER_NAME else ''
    project.method_recognition['master'] = master.get('id', '')
    project.decision_log[-1]['action'] = 'master_table_applied'


def import_method_file(project, path):
    """Import an XLS/XLSX/CSV method table as a complete, validated replacement."""
    imported = read_method_file(path)
    return replace_method(project, imported, label=Path(path).stem, source=Path(path).name,
                          sha256=core.checksum(str(path)), status='MANUAL_SELECTED',
                          message='User-imported method table; review the source.')


# Modules that use this one too: imported at the end, so that importing either first works.
from . import importers  # noqa: E402
