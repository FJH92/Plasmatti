"""The PerkinElmer WinLab32 instrument database (results.mdb, Jet 4), read without other libraries."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import datetime as _dt
import math
import mmap as _mmap
import struct as _struct

from . import core


_JET_PAGE = 4096
_JET_FIXED = {2: '<B', 3: '<h', 4: '<i', 5: '<q', 6: '<f', 7: '<d', 8: '<d'}
_JET_EPOCH = _dt.datetime(1899, 12, 30)
INSTRUMENT_DATABASE_FORMAT = 'PerkinElmer instrument database'


def _jet_u16(b, o):
    return _struct.unpack_from('<H', b, o)[0]


def _jet_u32(b, o):
    return _struct.unpack_from('<I', b, o)[0]


def _jet_text(b):
    """Jet 4 text: UTF-16, or 'compressed' (FF FE, one byte per character, a zero byte switching)."""
    if b[:2] == b'\xff\xfe':
        out, i, one, a = [], 0, True, b[2:]
        while i < len(a):
            if a[i] == 0:
                one = not one
                i += 1
            elif one:
                out.append(chr(a[i]))
                i += 1
            else:
                out.append(a[i:i + 2].decode('utf-16-le', errors='replace'))
                i += 2
        return ''.join(out)
    return bytes(b).decode('utf-16-le', errors='replace')


class AccessDatabase:
    """A Microsoft Access 2000-2003 (Jet 4) file, opened read-only. Only what Plasmatti needs: table
    definitions and rows (text, numbers, dates, yes/no, memo). Long binary fields (the stored spectra)
    are returned as their length unless asked for."""

    def __init__(self, path):
        self.path = str(path)
        self._file = open(self.path, 'rb')
        try:
            self.m = _mmap.mmap(self._file.fileno(), 0, access=_mmap.ACCESS_READ)
        except ValueError:
            self._file.close()
            raise ValueError(f'{Path(self.path).name} is empty.')
        if self.m[4:19] != b'Standard Jet DB' or self.m[0x14] != 1:
            self.close()
            raise ValueError(f'{Path(self.path).name} is not a Microsoft Access 2000-2003 database (results.mdb).')
        self.pages = len(self.m) // _JET_PAGE
        self._owned = None
        self._tables = None

    def close(self):
        """Close the database file."""
        try:
            self.m.close()
        finally:
            self._file.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _page(self, i):
        return self.m[i * _JET_PAGE:(i + 1) * _JET_PAGE]

    def _table_def(self, tdef):
        b = self._page(tdef)
        if b[0] != 2:
            raise ValueError(f'Database page {tdef} is not a table definition.')
        more, seen = _jet_u32(b, 4), {tdef}
        while more:
            # a damaged file can point back to a page already read: stop instead of reading forever (V11)
            if more in seen or more * _JET_PAGE >= len(self.m):
                raise ValueError(f'Database page {more} is not a valid continuation of table definition {tdef}: the file is damaged.')
            seen.add(more)
            extra = self._page(more)
            b += extra[8:]
            more = _jet_u32(extra, 4)
        n_cols, n_ridx = _jet_u16(b, 45), _jet_u32(b, 51)
        off = 63 + 12 * n_ridx
        cols = []
        for j in range(n_cols):
            c = b[off + 25 * j:off + 25 * (j + 1)]
            cols.append({'type': c[0], 'num': _jet_u16(c, 5), 'var': _jet_u16(c, 7), 'flags': c[15],
                         'fixed': _jet_u16(c, 21), 'size': _jet_u16(c, 23)})
        off += 25 * n_cols
        for c in cols:
            ln = _jet_u16(b, off)
            c['name'] = b[off + 2:off + 2 + ln].decode('utf-16-le')
            off += 2 + ln
        return cols

    def _owner_pages(self):
        if self._owned is None:
            owned, m = {}, self.m
            for i in range(1, self.pages):
                o = i * _JET_PAGE
                if m[o] == 1 and m[o + 1] == 1:
                    owned.setdefault(_struct.unpack_from('<I', m, o + 4)[0], []).append(i)
            self._owned = owned
        return self._owned

    def tables(self):
        """The user tables of the database: {table name: table page number}."""
        if self._tables is None:
            out = {}
            for row in self._rows(2, self._table_def(2), None, {'Name', 'Id', 'Type'}):
                if row.get('Type') == 1 and row.get('Name') and row.get('Id') is not None:
                    out[row['Name']] = row['Id'] & 0x00FFFFFF
            self._tables = out
        return self._tables

    def rows(self, table, result_index=None, columns=None, binary=False):
        """The rows of a table as dicts; result_index: only the rows whose first column (an int32, the
        ResultIndex of the instrument database) has this value, checked before the row is read."""
        if table not in self.tables():
            raise ValueError(f'The database has no table "{table}": it is not a PerkinElmer results database.')
        tdef = self.tables()[table]
        return list(self._rows(tdef, self._table_def(tdef), result_index,
                               None if columns is None else set(columns), binary))

    def _follow(self, pg, row):
        b = self._page(pg)
        start = _jet_u16(b, 14 + 2 * row) & 0x1FFF
        end = _JET_PAGE if row == 0 else _jet_u16(b, 14 + 2 * (row - 1)) & 0x1FFF
        return b[start:end]

    def _rows(self, tdef, cols, result_index, want, binary=False):
        pages = self._owner_pages().get(tdef, [])
        moved = set()                         # rows read through a pointer, not a second time on their own page
        for pg in pages:
            b = self._page(pg)
            for j in range(_jet_u16(b, 12)):
                pos = _jet_u16(b, 14 + 2 * j)
                if pos & 0x4000 and not pos & 0x8000:
                    data = b[pos & 0x1FFF:(pos & 0x1FFF) + 4]
                    moved.add((_struct.unpack_from('<I', data)[0] >> 8, data[0]))
        first = min(cols, key=lambda c: c['num'])
        quick = result_index is not None and first['flags'] & 1 and first['type'] == 4
        for pg in pages:
            b = self._page(pg)
            end = _JET_PAGE
            for j in range(_jet_u16(b, 12)):
                pos = _jet_u16(b, 14 + 2 * j)
                start = pos & 0x1FFF
                deleted = bool(pos & 0x8000) or start == 0
                data = b[start:end] if not deleted else b''
                if start:
                    end = start
                if deleted or (pg, j) in moved:
                    continue
                if pos & 0x4000:
                    data = self._follow(_struct.unpack_from('<I', data[:4])[0] >> 8, data[0])
                if quick and _struct.unpack_from('<i', data, 2 + first['fixed'])[0] != result_index:
                    continue
                row = self._crack(data, cols, want, binary)
                if row is not None and (result_index is None or quick or row.get(first['name']) == result_index):
                    yield row

    def _crack(self, r, cols, want, binary):
        if len(r) < 3:
            return None
        n = _jet_u16(r, 0)
        pos = len(r) - (n + 7) // 8
        mask = r[pos:]
        var_offsets = []
        if any(not c['flags'] & 1 for c in cols):
            nv = _jet_u16(r, pos - 2)
            var_offsets = [_jet_u16(r, pos - 4 - 2 * k) for k in range(nv + 1)]
        out = {}
        for c in cols:
            name = c['name']
            if want is not None and name not in want:
                continue
            i, t = c['num'], c['type']
            present = i < n and bool(mask[i // 8] & (1 << (i % 8)))
            if t == 1:                                           # yes/no: the null-mask bit itself
                out[name] = present
                continue
            if not present:
                out[name] = None
                continue
            if c['flags'] & 1:
                raw = r[2 + c['fixed']:2 + c['fixed'] + c['size']]
            elif c['var'] + 1 < len(var_offsets):
                raw = r[var_offsets[c['var']]:var_offsets[c['var'] + 1]]
            else:
                out[name] = None
                continue
            if t in _JET_FIXED:
                v = _struct.unpack_from(_JET_FIXED[t], raw)[0]
                if t == 8:
                    try:
                        v = _JET_EPOCH + _dt.timedelta(days=v)
                    except (OverflowError, ValueError):
                        v = None
                elif t == 5:
                    v = v / 10000
                out[name] = v
            elif t == 10:
                out[name] = _jet_text(raw)
            elif t == 12:
                data = self._long_value(raw)
                out[name] = None if data is None else _jet_text(data)
            elif t == 11:
                out[name] = self._long_value(raw) if binary else (_jet_u32(raw, 0) & 0x3FFFFFFF if len(raw) >= 4 else None)
            elif t == 15:
                out[name] = bytes(raw).hex()
            else:
                out[name] = bytes(raw)
        return out

    def _long_value(self, raw):
        if len(raw) < 12:
            return None
        head = _jet_u32(raw, 0)
        length = head & 0x3FFFFFFF
        if head & 0x80000000:
            return bytes(raw[12:12 + length])
        ptr = _jet_u32(raw, 4)
        if head & 0x40000000:
            return self._follow(ptr >> 8, ptr & 0xFF)[:length]
        if length > len(self.m):
            raise ValueError('A stored value is longer than the database file: the file is damaged.')
        out, seen = b'', set()
        while ptr and len(out) < length:
            # every part once (V11)
            if ptr in seen:
                raise ValueError('A stored value points back to a part already read: the file is damaged.')
            seen.add(ptr)
            data = self._follow(ptr >> 8, ptr & 0xFF)
            if len(data) < 4:
                raise ValueError('A stored value has a part without its link: the file is damaged.')
            ptr = _jet_u32(data, 0)
            out += data[4:]
        return out[:length]


def _instrument_stamp(t):
    return t.strftime('%d-%b-%y  %H:%M:%S') if t else ''


def is_instrument_database(path):
    """True when `path` is a WinLab32 result database (.mdb)."""
    return Path(str(path)).suffix.lower() == '.mdb'


def instrument_sessions(path):
    """The days (results data sets) of an instrument database, newest first: {'key', 'name', 'date',
    'samples', 'measurements', 'methods', 'first_samples'}. 'key' is the database's ResultIndex."""
    with AccessDatabase(path) as db:
        names = {}
        for m in db.rows('Methods', columns=['ResultIndex', 'MethodName']):
            if m.get('MethodName') and m['MethodName'] not in names.setdefault(m['ResultIndex'], []):
                names[m['ResultIndex']].append(m['MethodName'])
        samples = defaultdict(list)
        for s in db.rows('Sampinfo', columns=['ResultIndex', 'SampleIndex', 'SampleType', 'SampleID', 'DateTime']):
            if s.get('SampleType') == 0:
                samples[s['ResultIndex']].append(s)
        out = []
        for r in db.rows('Results'):
            key = r['ResultIndex']
            got = sorted(samples.get(key, []), key=lambda s: s['SampleIndex'])
            times = [s['DateTime'] for s in got if s.get('DateTime')]
            day = min(times) if times else r.get('DateTimeAppended')
            out.append({'key': key, 'name': r.get('ResultName') or f'Data set {key}', 'date': day,
                        'samples': len(got), 'measurements': r.get('Measurements'), 'methods': names.get(key, []),
                        'first_samples': [s.get('SampleID') or '' for s in got[:6]]})
    return sorted(out, key=lambda s: s['date'] or _dt.datetime.min, reverse=True)


def session_label(s):
    """One line describing a session of the result database: date, name and methods."""
    day = s['date'].strftime('%d.%m.%Y') if s.get('date') else '?'
    return f'{day}  "{s["name"]}"' + (f'  ({", ".join(s["methods"])})' if s.get('methods') else '')


def instrument_samples(path, key):
    """The samples of one day of the instrument database in measurement order: [(measurement, position or
    None, name)] (the instrument's own calibration solutions are not included)."""
    with AccessDatabase(path) as db:
        rows = [s for s in db.rows('Sampinfo', key, columns=['ResultIndex', 'SampleIndex', 'SampleType', 'SampleID',
                                                                 'AutoSamplerLocation'])
                if s.get('SampleType') == 0]
    out = []
    for s in sorted(rows, key=lambda s: s['SampleIndex']):
        pos = str(s.get('AutoSamplerLocation') or '').strip()
        out.append((s['SampleIndex'], int(pos) if pos.isdigit() else None, s.get('SampleID') or ''))
    return out


def apply_name_edits(readings, names):
    """Names the analyst edited in Plasmatti ({measurement: name}). The edited name is used from here on
    (identification, results); the instrument's name is kept in instrument_sample_id and in a note on
    every reading. The instrument database is not changed. Returns the lines for the run notes."""
    names = {int(k): str(v).strip() for k, v in (names or {}).items() if str(v).strip()}
    done = {}
    for r in readings:
        new = names.get(r.sequence)
        if new is None or new == r.sample_id:
            continue
        done[r.sequence] = (r.sample_id, new)
        r.instrument_sample_id = r.sample_id
        r.sample_id = new
        r.import_notes.append(f'Name edited in Plasmatti: the instrument name is "{r.instrument_sample_id}", '
                              f'the name used is "{new}".')
    if not done:
        return []
    return [f'Sample names edited in Plasmatti ({len(done)}; the instrument database is unchanged): ' +
            '; '.join(f'measurement {k} "{a}" -> "{b}"' for k, (a, b) in sorted(done.items())) + '.']


def find_session(path, text):
    """The database key of the day named by text: its name as the instrument shows it ("02122026 - Name"),
    its date (02.12.2026 or 2026-12-02) or its number in the database."""
    days = instrument_sessions(path)
    text = str(text).strip()
    hits = [d for d in days if d['name'].strip().lower() == text.lower()]
    if not hits:
        for fmt in ('%d.%m.%Y', '%Y-%m-%d'):
            try:
                day = _dt.datetime.strptime(text, fmt).date()
            except ValueError:
                continue
            hits = [d for d in days if d.get('date') and d['date'].date() == day]
    if not hits and text.isdigit():
        hits = [d for d in days if d['key'] == int(text)]
    if len(hits) != 1:
        listed = '\n'.join('  ' + session_label(d) for d in days[:15])
        raise ValueError((f'No day "{text}" in the instrument database.' if not hits else
                          f'More than one day matches "{text}"; give the day\'s name.') +
                         f'\nNewest days in the database:\n{listed}')
    return hits[0]['key']


def read_instrument_session(path, key, precision='reported'):
    """One day of the instrument database as Plasmatti readings, like the replicate CSV export of that
    day: the samples (not the instrument's own calibration solutions), every replicate attempt in order,
    the instrument's mean, SD and %RSD, and Conc (Calib) for the double-dilution check. The values are the
    instrument's reported (rounded) numbers, exactly what the CSV export of the same day holds, so a database
    import gives the same results as the CSV export (checked on every day of 2026 in the tested database);
    precision='full' takes the stored numbers at full precision instead (not used by the program)."""
    def value(number, text):
        if precision != 'reported':
            return number
        return importers.optional_number(text, decimal='dot') if text not in (None, '') else None

    with AccessDatabase(path) as db:
        result = [r for r in db.rows('Results') if r['ResultIndex'] == key]
        if not result:
            raise ValueError(f'The database has no data set {key}. Choose the day again.')
        name = result[0].get('ResultName') or f'data set {key}'
        info = db.rows('Sampinfo', key)
        samples = {s['SampleIndex']: s for s in info if s.get('SampleType') == 0}
        means = db.rows('Mean', key)
        reps = defaultdict(list)
        for r in db.rows('Repl', key, columns=['ResultIndex', 'SampleIndex', 'MeanIndex', 'ReplicateNumber', 'DateTime',
                                               'ConcInSampUnits', 'RptdConcInSampUnits', 'ErrorCode']):
            r['ConcInSampUnits'] = value(r['ConcInSampUnits'], r['RptdConcInSampUnits'])
            reps[(r['SampleIndex'], r['MeanIndex'])].append(r)
        events = defaultdict(list)
        for e in db.rows('LogRepl', key, columns=['ResultIndex', 'SampleIndex', 'MeanIndex', 'Message']):
            if e.get('Message'):
                events[(e['SampleIndex'], e['MeanIndex'])].append(' '.join(e['Message'].split()))
        methods = sorted({m['MethodName'] for m in db.rows('Methods', key) if m.get('MethodName')})
    readings, warnings = [], []
    for m in sorted(means, key=lambda m: (m['SampleIndex'], m['MeanIndex'])):
        s = samples.get(m['SampleIndex'])
        if s is None:
            continue
        ch = importers.canonical_channel(m['AnalyteName'], allow_unknown=False)
        pos = str(s.get('AutoSamplerLocation') or '').strip()
        item = core.Reading(m['SampleIndex'], int(pos) if pos.isdigit() else None, s.get('SampleID') or '', ch,
                       source=f'{path} :: {name}', acquisition_time=_instrument_stamp(m.get('DateTimeComplete')))
        units_ok = m.get('CalibUnits') == 'mg/L' and m.get('SampleUnits') == 'mg/L'
        for r in sorted(reps[(m['SampleIndex'], m['MeanIndex'])], key=lambda r: r['ReplicateNumber']):
            item.exported_replicate_count += 1
            item.replicate_times.append(_instrument_stamp(r.get('DateTime')))
            v = r.get('ConcInSampUnits')
            if not units_ok:
                item.instrument_error = f'Instrument value/units unavailable: {m.get("CalibUnits")!r}, {m.get("SampleUnits")!r}'
            elif v is None or not math.isfinite(v):
                code = r.get('ErrorCode') or m.get('ErrorCode')
                item.instrument_error = ('Instrument result unavailable: ' + (r.get('RptdConcInSampUnits') or 'no value')
                                         + (f' (instrument error code {code})' if code else ''))
            else:
                item.replicates.append(float(v))
        item.instrument_mean = value(m.get('ConcInSampUnits'), m.get('RptdConcInSampUnits'))
        item.instrument_sd = value(m.get('ConcStdDevInSampUnits'), m.get('RptdStdDevInSampUnits'))
        rsd = m.get('ConcRSD')
        item.instrument_rsd = round(rsd, 2) if precision == 'reported' and rsd is not None else rsd
        item.calibration_mean = value(m.get('ConcInCalibUnits'), m.get('RptdConcInCalibUnits'))
        for text in events.get((m['SampleIndex'], m['MeanIndex']), []):
            item.import_notes.append(f'Instrument message: {text}')
        readings.append(item)
    if not readings:
        raise ValueError(f'"{name}" has no sample measurements in the database.')
    if all(r.instrument_error for r in readings):
        raise ValueError(f'"{name}" has no concentration (mg/L) values, only intensities, so nothing can be calculated.')
    counts = sorted({x.exported_replicate_count for x in readings})
    if any(n != 5 for n in counts):
        warnings.append(f'Nonstandard replicate counts: {counts}; confirm report completeness.')
    no_position = sorted({r.sequence for r in readings if r.position is None})
    if no_position:
        warnings.append(f'{len(no_position)} measurement(s) have no autosampler position in the database '
                        f'(measured by hand): {", ".join(map(str, no_position[:10]))}.')
    imp = importers.Imported(readings, warnings, INSTRUMENT_DATABASE_FORMAT)
    imp.session = {'key': key, 'name': name, 'methods': methods, 'path': str(path)}
    return imp


# Modules that use this one too: imported at the end, so that importing either first works.
from . import importers  # noqa: E402
