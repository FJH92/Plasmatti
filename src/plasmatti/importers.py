"""Reading the files of one run: PerkinElmer CSV, PDF and workbooks, autosampler files, standards."""
from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Dict
from typing import List
from typing import Optional
from typing import Sequence
from typing import Tuple
import csv
import io
import math
import re
import unicodedata

from . import tables
from . import recognition
from . import core
from . import vendor_exports
from . import methods
from . import winlab_db


def load_files(paths: Sequence[str], autosampler_path: Optional[str] = None, details=None,
               session=None, names=None, profile=None) -> Tuple[List[core.Reading], List[str]]:
    """session: the day to read from an instrument database (results.mdb), as its key.
    names: sample names the analyst edited for a database import, {measurement: name}.
    profile: how to read the export of another instrument (see parse_vendor_table), when it is not recognised."""
    return load_run_files(paths, autosampler_path=autosampler_path, details=details, session=session, names=names,
                          profile=profile)
# Explicit adapters for the file layouts of WinLab32 sessions of 2016--2026.
#
# Raw records, summary exports, edited calculation workbooks and final reports
# are different sources. In particular an edited AVG file is NEVER an implicit
# replacement for a native measurement export. See docs/ARCHIVE_FINDINGS.md.
#
# Parsing rules
# -------------
# * Numbers are parsed with an explicit format ('dot', 'comma' or a strict
#   'auto' that refuses genuinely ambiguous text such as ``1,234``).
# * The PerkinElmer replicate PDF reader uses the observed en-US export format
#   (dot decimal, comma thousands), reads ``%RSD: 1,594.93`` correctly, records
#   every timestamped replicate attempt, and marks concentration-less attempts
#   as explicit instrument errors.
# * CSV/PDF cross-checks report coverage, identity, replicate counts, replicate
#   values, summary statistics, error states and acquisition times separately.
# * Standard-group aliases match with token boundaries, not substrings.
# * Method application is a complete, validated, transactional replacement.

CHANNEL_PATTERN = re.compile(r'^\s*([A-Z][a-z]?)\s+(\d{3}(?:[.,]\d{1,4})?)\s*(axial|radial|unknown)?\s*$', re.I)
WAVE_PATTERN = re.compile(r'^\s*(\d{3}(?:[.,]\d{1,4})?)\s*(axial|radial)\s*$', re.I)

_THOUSANDS_DOT = re.compile(r'^[+\-]?\d{1,3}(?:,\d{3})+(?:\.\d*)?(?:[eE][+\-]?\d+)?$')
_THOUSANDS_COMMA = re.compile(r'^[+\-]?\d{1,3}(?:\.\d{3})+(?:,\d*)?$')
_AMBIGUOUS_GROUPING = re.compile(r'^[+\-]?[1-9]\d{0,2}(?:,\d{3})+$')


def number(value, *, decimal='auto'):
    """Convert one exported cell/text to a finite float.

    decimal='dot'   : ``.`` is the decimal mark; commas must be valid
                      thousands groups (``11,786.66``). Used for PerkinElmer
                      CSV/PDF/XLS exports and Plasmatti's own CSV formats.
    decimal='comma' : ``,`` is the decimal mark; dots must be thousands groups.
    decimal='auto'  : legacy convenience for typed/labelled values. A value
                      with both marks is unambiguous; a comma-only value is a
                      decimal comma UNLESS it is a valid thousands grouping
                      such as ``1,234`` -- that is refused as ambiguous.

    Censored values, saturation markers, booleans and nonfinite numbers are
    never converted.
    """
    if isinstance(value, bool):
        raise ValueError('Boolean is not a concentration.')
    if isinstance(value, (int, float)):
        result = float(value)
        if not math.isfinite(result):
            raise ValueError('Nonfinite number.')
        return result
    text = unicodedata.normalize('NFKC', str(value)).strip().replace('−', '-').replace(' ', '')
    text = re.sub(r"[\s'’]", '', text)
    if not text or any(c in text for c in '<>~='):
        raise ValueError(f'Not a numerical value: {value!r}')
    if decimal == 'dot':
        if ',' in text:
            if not _THOUSANDS_DOT.match(text):
                raise ValueError(f'Not a dot-decimal number with valid thousands groups: {value!r}')
            text = text.replace(',', '')
    elif decimal == 'comma':
        if '.' in text:
            if not _THOUSANDS_COMMA.match(text):
                raise ValueError(f'Not a comma-decimal number with valid thousands groups: {value!r}')
            text = text.replace('.', '')
        text = text.replace(',', '.')
    elif decimal == 'auto':
        if ',' in text and '.' in text:
            text = text.replace(',', '') if text.rfind('.') > text.rfind(',') else text.replace('.', '').replace(',', '.')
        elif ',' in text:
            if _AMBIGUOUS_GROUPING.match(text):
                raise ValueError(f'Ambiguous number {value!r}: thousands separator or decimal comma? '
                                 'Enter it without grouping (e.g. 1234 or 1.234).')
            if text.count(',') > 1:
                raise ValueError(f'Not a numerical value: {value!r}')
            text = text.replace(',', '.')
    else:
        raise ValueError(f'Unknown decimal convention {decimal!r}.')
    try:
        result = float(text)
    except ValueError:
        raise ValueError(f'Not a numerical value: {value!r}') from None
    if not math.isfinite(result):
        raise ValueError('Nonfinite number.')
    return result


def optional_number(value, *, decimal='auto'):
    """The number in `value`, or None when it is empty or not a number."""
    if value is None or str(value).strip() == '':
        return None
    try:
        return number(value, decimal=decimal)
    except (ValueError, TypeError):
        return None


def label_number(text):
    """Number inside a vial label such as ``Hg 0,2 ppm`` (decimal comma allowed).

    ``1,000 ppm`` is refused as ambiguous rather than read as 1 mg/L.
    """
    return number(text, decimal='auto')


def canonical_channel(value, *, allow_unknown=True):
    """The standard form of a wavelength name, for example "ca 317,93 Axial" gives "Ca 317.930 axial".

    Raises ValueError when the name cannot be read, or when the view is missing and not allowed."""
    m = CHANNEL_PATTERN.fullmatch(str(value))
    if not m:
        raise ValueError(f'Unresolved analytical channel: {value!r}')
    wave = number(m[2].replace(',', '.'), decimal='dot')
    rounded = round(wave, 3)
    if abs(wave - rounded) > 1e-8:
        raise ValueError(f'Unsupported wavelength precision: {value!r}')
    view = (m[3] or 'unknown').lower()
    if view == 'unknown' and not allow_unknown:
        raise ValueError(f'Axial/radial view is not given: {value!r}')
    return f'{m[1].capitalize()} {rounded:.3f} {view}'


def normalized_name(value):
    """A name with Unicode normalised, spaces collapsed and case folded, for comparing names."""
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', str(value))).strip().casefold()


def decode_file(path):
    """The text of a file, read as UTF-16, UTF-8 or Windows-1252, whichever fits."""
    b = Path(path).read_bytes()
    if b[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return b.decode('utf-16')
    try:
        return b.decode('utf-8-sig')
    except UnicodeDecodeError:
        return b.decode('cp1252')


@dataclass
class Imported:
    """What an importer read from one file: the readings, the warnings, the format, and whether it is the export
    of another instrument (and calibrated with solid standards)."""
    readings: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    source_format: str = ''
    processed: bool = False
    vendor: bool = False          # the export of another instrument's software
    solid_calibrated: bool = False   # its concentrations are in the solid (mg/kg), calibrated with solid standards


# --------------------------------------------------------------------------
# Native PerkinElmer replicate CSV (Crystal Reports layout)
# --------------------------------------------------------------------------

def _time_text(text):
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def parse_crystal_csv(path):
    """The 56-column Crystal Reports export found in the three September runs.

    Labels AND shape are checked. Every CSV row is a measurement attempt;
    repeated values are NOT deduplicated. The actual sample concentration is
    the second concentration, not net intensity or calibration concentration.
    """
    pass
    results = {}
    warnings = []
    for lineno, row in enumerate(csv.reader(io.StringIO(decode_file(path))), 1):
        if not any(str(x).strip() for x in row):
            continue
        cells = [str(x).strip() for x in row]
        if len(cells) != 56 or cells[8] != 'Seq. No.' or cells[11] != 'AS Loc:' or cells[16] != 'Analyte':
            raise ValueError(f'CSV row {lineno}: not the verified Crystal replicate layout (56 columns).')
        seq, pos = int(number(cells[10], decimal='dot')), int(number(cells[12], decimal='dot'))
        name = cells[9]
        ch = canonical_channel(cells[24], allow_unknown=False)
        key = seq, ch
        if key not in results:
            results[key] = core.Reading(seq, pos, name, ch, source=str(path), acquisition_time=cells[14])
        item = results[key]
        if item.sample_id != name or item.position != pos:
            raise ValueError('Duplicate sequence has conflicting identity.')
        item.exported_replicate_count += 1
        item.replicate_times.append(cells[32])
        if cells[27] != 'mg/L' or cells[29] != 'mg/L':
            item.instrument_error = 'Instrument value/units unavailable: ' + repr(cells[26:30])
            item.import_notes.append(f'CSV row {lineno}: {cells[26:30]}')
        else:
            val = optional_number(cells[28], decimal='dot')
            if val is None:
                item.instrument_error = f'Instrument result unavailable: {cells[28] or cells[26]}'
                item.import_notes.append(f'CSV row {lineno}: {cells[26:30]}')
            else:
                item.replicates.append(val)
        for label, field_name, delta in [('Mean:', 'instrument_mean', 3), ('SD:', 'instrument_sd', 3), ('%RSD:', 'instrument_rsd', 1)]:
            try:
                idx = cells.index(label)
            except ValueError:
                continue
            v = optional_number(cells[idx + delta], decimal='dot')
            old = getattr(item, field_name)
            if old is not None and v is not None and abs(old - v) > 1e-9:
                raise ValueError(f'Inconsistent repeated {label} for sequence {seq}, {ch}.')
            setattr(item, field_name, v)
        # Conc (Calib) of the Mean row: the number right after "Mean:", when the headings read
        # Conc (Calib) then Conc (Sample) (until 21 October 2026 a fixed column was read, which held the
        # word "Mean:", so the double-dilution check never ran on CSV runs).
        if 'Mean:' in cells and 'Conc (Calib)' in cells and 'Conc (Sample)' in cells and \
                cells.index('Conc (Calib)') < cells.index('Conc (Sample)'):
            m = cells.index('Mean:')
            if m + 2 < len(cells) and cells[m + 2] in ('mg/L', 'mg/l'):
                item.calibration_mean = optional_number(cells[m + 1], decimal='dot')
    if not results:
        raise ValueError('No replicate records in CSV.')
    counts = sorted({x.exported_replicate_count for x in results.values()})
    if any(n != 5 for n in counts):
        warnings.append(f'Nonstandard replicate counts: {counts}; confirm report completeness.')
    if any(n > 5 for n in counts):
        raise ValueError('More than five attempts per sequence/channel: possible combined or duplicated reports.')
    for item in results.values():
        if len(item.replicates) != item.exported_replicate_count:
            item.import_notes.append('At least one replicate attempt has no concentration; no automatic partial acceptance.')
    return Imported(list(results.values()), warnings, 'PerkinElmer Crystal replicate CSV')
# --------------------------------------------------------------------------
# PerkinElmer instrument database (results.mdb)
# --------------------------------------------------------------------------
# The Optima software keeps every measurement in one Microsoft Access (Jet 4) file, results.mdb: one
# "results data set" per day, with the samples, the autosampler positions, every replicate and the
# instrument's means. Plasmatti reads it directly, read-only, with its own small reader (standard
# library only: no Microsoft Access or database driver is needed). Checked against an independent
# reader on every row of a 231 MB database (640 000 rows, 0 differences) and against the replicate
# CSV exports of the same days (49 452 measurements, 0 differences in the values the CSV holds).
# The weighing and dilution fields of the database can be empty (they were empty in the tested database): the
# dissolution file stays the source of the preparation values.


# --------------------------------------------------------------------------
# Native-text PerkinElmer replicate PDF
# --------------------------------------------------------------------------

_PDF_NUM = r'[+\-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+\-]?\d+)?'
_PDF_TIME = re.compile(r'(\d{1,2}-[A-Za-z]{3}-\d{2}\s+\d{1,2}:\d{2}:\d{2})')
PDF_SAMPLE_ROW_RE = re.compile(r'^\s*(' + _PDF_NUM + r')\s+mg/L\s+(' + _PDF_NUM + r')\s+mg/L\b', re.I)
PDF_SEQ_RE = re.compile(r'Seq\.\s*No\.\s*(\d+)\s+AS\s*Loc:\s*(\d+)(?:.*?Date:\s*(.+?))?\s*$', re.I)
PDF_ID_RE = re.compile(r'^\s*Sample\s*ID:\s*(.*?)\s*$', re.I)
PDF_MGL_RE = re.compile(r'(' + _PDF_NUM + r')\s*mg/L', re.I)
PDF_RSD_RE = re.compile(r'%RSD:\s*(' + _PDF_NUM + r')', re.I)
PDF_ERROR_RE = re.compile(r'saturat|\bcode\s*\d+|overrange|over\s*range|error', re.I)


def _decimals(text):
    text = str(text)
    if 'e' in text.lower():
        return None
    return len(text.split('.', 1)[1]) if '.' in text else 0


def _open_pdf(path):
    try:
        import pymupdf as fitz  # PyMuPDF >= 1.24 preferred module name
    except ImportError:
        try:
            import fitz  # type: ignore
        except ImportError as exc:
            raise RuntimeError('PDF import requires PyMuPDF. Install requirements.txt.') from exc
    return fitz.open(path)


def classify_pdf(path):
    """Say what a PDF is from its first pages, not from its name.

    ``'replicate'``: PerkinElmer per-replicate report (Seq. No., Sample ID, Conc (Sample));
    ``'summary'``: the mean-data (AVG+STDEV) printout; ``'other'``: readable text of
    something else; ``'unknown'``: unreadable, scanned or PyMuPDF missing.
    Many files are named after the person or the date ("11102021 - analyst.pdf"),
    so the name alone would hide most replicate reports.
    """
    try:
        doc = _open_pdf(path)
        try:
            text = ''.join(doc[i].get_text() for i in range(min(2, len(doc))))
        finally:
            doc.close()
    except Exception:
        return 'unknown'
    if not text.strip():
        return 'unknown'
    if 'Conc (Sample)' in text and 'Sample ID' in text and 'Seq. No' in text:
        return 'replicate'
    if 'Mean Data' in text:
        return 'summary'
    return 'other'


def classify_csv(path):
    """``'replicate'`` for the native Crystal Reports replicate CSV or Plasmatti's normalized CSV, else ``'other'``."""
    try:
        with open(path, 'rb') as fh:
            head = fh.read(1200).decode('utf-8', errors='replace')
    except OSError:
        return 'unknown'
    if 'Seq. No.' in head or head.lstrip().lower().startswith('sequence,position,sample_id,channel'):
        return 'replicate'
    return 'other'


BASIS_NOTE_START = 'Dilution check not possible: '
EXCEL_BASIS_NOTE = (BASIS_NOTE_START + 'made from an Excel summary without a Conc (Calib) column, so Plasmatti could '
                    'not check that the instrument did not already apply a dilution or a weight (the replicate CSV and '
                    'PDF have both Conc (Calib) and Conc (Sample)).')


VENDOR_BASIS_NOTE = (BASIS_NOTE_START + 'the export of another instrument gives one concentration for each measurement, so '
                     'Plasmatti could not check that the instrument did not already apply a dilution or a weight. Check '
                     'that the export holds the concentration in the measured solution, before any dilution, weight or '
                     'volume correction.')


def basis_note(missing, total):
    """The note for an Agilent export in which some measurements have no calibration concentration."""
    return (BASIS_NOTE_START + f'the file has no Conc (Calib) for {missing} of {total} measurements, so for these '
            'Plasmatti could not check that the instrument did not already apply a dilution or a weight. Check the '
            'sample settings of the instrument method, or export the run again with both concentration columns.')


def parse_perkinelmer_replicate_pdf(path, precision=None):
    """Parse a native-text Optima replicate report.

    Format interpretation (explicit, observed in the 2026 exports): dot decimal
    mark, comma thousands separators (``3,491.3``; ``%RSD: 1,594.93``). Sample
    identity switches at the ``Seq. No. / Sample ID`` header lines, which do not
    repeat on continuation pages. Each timestamped row inside a channel block
    is one replicate attempt; attempts without a ``mg/L`` concentration (for
    example intensity-only or ``Saturated (code 2)`` rows) make the record
    an explicit instrument error, never a shorter replicate list.

    ``precision`` (optional dict) receives the printed decimals of each value,
    keyed by (sequence, channel), for tolerance-aware cross-checks.
    Scanned image-only PDFs are unsupported (no silent OCR).
    """
    pass
    doc = _open_pdf(path)
    if len(doc) == 0:
        raise ValueError('The PDF has no pages.')
    measurements: Dict[tuple, core.Reading] = {}
    current_sample = None
    pending_seq = None
    current = None
    rows_with_values = 0
    saw_header = False
    calib_first = None   # True when the column headings read "Conc (Calib)" then "Conc (Sample)"
    try:
        for page_idx, page in enumerate(doc):
            for line in page.get_text(sort=True).splitlines():
                stripped = line.strip()
                if not stripped:
                    continue
                if 'Conc (Calib)' in stripped and 'Conc (Sample)' in stripped:
                    order = stripped.index('Conc (Calib)') < stripped.index('Conc (Sample)')
                    calib_first = order if calib_first in (None, order) else False
                    continue
                seq_match = PDF_SEQ_RE.search(stripped)
                if seq_match:
                    pending_seq = (int(seq_match.group(1)), int(seq_match.group(2)), _time_text(seq_match.group(3)))
                    continue
                id_match = PDF_ID_RE.match(stripped)
                if id_match and pending_seq is not None:
                    current_sample = (pending_seq[0], pending_seq[1], id_match.group(1).strip(), pending_seq[2])
                    pending_seq = None
                    current = None
                    saw_header = True
                    continue
                if current_sample is None:
                    continue
                if CHANNEL_PATTERN.fullmatch(stripped):
                    try:
                        elem, wave, view = core.split_channel(canonical_channel(stripped))
                    except ValueError:
                        current = None
                        continue
                    channel = f'{elem} {wave} {view}'
                    key = (current_sample[0], channel)
                    known = measurements.get(key)
                    if known is not None and (known.position, ' '.join(known.sample_id.split())) != (
                            current_sample[1], ' '.join(current_sample[2].split())):
                        # the same sequence number for another sample: two measurements, never merged (F3)
                        raise ValueError(
                            f'The PDF has sequence number {current_sample[0]} twice for different samples ("{known.sample_id}" '
                            f'at position {known.position} and "{current_sample[2]}" at position {current_sample[1]}), so its '
                            'measurements cannot be told apart. Import the instrument database or the CSV export of this '
                            'day instead.')
                    if key not in measurements:
                        measurements[key] = core.Reading(
                            sequence=current_sample[0], position=current_sample[1],
                            sample_id=current_sample[2], channel=channel,
                            source=str(path), acquisition_time=current_sample[3])
                        if precision is not None:
                            precision[key] = {'replicates': [], 'mean': None, 'sd': None, 'rsd': None}
                    current = measurements[key]
                    continue
                if current is None:
                    continue
                key = (current.sequence, current.channel)
                prec = precision.get(key) if precision is not None else None
                row = PDF_SAMPLE_ROW_RE.match(line)
                time_match = _PDF_TIME.search(stripped)
                if row:
                    current.replicates.append(number(row.group(2), decimal='dot'))
                    current.exported_replicate_count += 1
                    if time_match:
                        current.replicate_times.append(_time_text(time_match.group(1)))
                    if prec is not None:
                        prec['replicates'].append(_decimals(row.group(2)))
                    rows_with_values += 1
                elif re.match(r'^\s*Mean:', line):
                    nums = PDF_MGL_RE.findall(line)
                    if nums:
                        current.instrument_mean = number(nums[-1], decimal='dot')
                        if calib_first and len(nums) >= 2:
                            # Kept for the check that the instrument did not already apply a dilution.
                            current.calibration_mean = number(nums[0], decimal='dot')
                        if prec is not None:
                            prec['mean'] = _decimals(nums[-1])
                elif re.match(r'^\s*SD:', line):
                    nums = PDF_MGL_RE.findall(line)
                    if nums:
                        current.instrument_sd = number(nums[-1], decimal='dot')
                        if prec is not None:
                            prec['sd'] = _decimals(nums[-1])
                elif re.match(r'^\s*%RSD:', line):
                    m = PDF_RSD_RE.search(line)
                    if m:
                        current.instrument_rsd = number(m.group(1), decimal='dot')
                        if prec is not None:
                            prec['rsd'] = _decimals(m.group(1))
                elif time_match:
                    # A replicate attempt without a sample concentration.
                    current.exported_replicate_count += 1
                    current.replicate_times.append(_time_text(time_match.group(1)))
                    rest = stripped.replace(time_match.group(1), ' ').strip()
                    if PDF_ERROR_RE.search(rest):
                        current.instrument_error = 'Instrument error: ' + re.sub(r'\s+', ' ', rest)
                    elif not current.instrument_error:
                        current.instrument_error = 'Instrument result unavailable: no mg/L concentration reported for an attempt.'
                elif PDF_ERROR_RE.search(stripped):
                    current.instrument_error = 'Instrument error: ' + re.sub(r'\s+', ' ', stripped)
            if page_idx == 0 and not saw_header:
                raise ValueError('This PDF is not a supported PerkinElmer replicate report (older reports with channel names '
                                 'that lack the axial/radial view, or truncated names such as "Ca 317.933 r", are not read).')
    finally:
        doc.close()
    if not measurements or rows_with_values == 0:
        if measurements:
            raise ValueError('This report has no concentration (mg/L) values, only intensities, so nothing can be '
                             'calculated. Re-export it after the calibration (a method without a calibration cannot be reported).')
        raise ValueError('No numerical replicates were extracted. Use a native-text PerkinElmer report '
                         '(a scanned image or a report in an older layout without axial/radial views is not supported).')
    for item in measurements.values():
        if not calib_first:
            item.calibration_mean = None   # column order not established: no guess
        if item.instrument_error and item.replicates:
            item.import_notes.append('At least one replicate attempt has no concentration; no automatic partial acceptance.')
    return sorted(measurements.values(), key=lambda r: (r.sequence, r.element, r.channel))


# --------------------------------------------------------------------------
# Summary / AVG workbooks (optional, historical, cross-check)
# --------------------------------------------------------------------------

def _find_label(row, label):
    target = normalized_name(label)
    for c, v in enumerate(row):
        if normalized_name(v) == target:
            return c
    return None


def _after(row, label):
    c = _find_label(row, label)
    return row[c + 1] if c is not None and c + 1 < len(row) else ''


def parse_summary_workbook(path):
    """Untouched 28-column and cleaned 5/6-column AVG+STDEV reports."""
    pass
    out = []
    ordinal = 0
    ident = None
    fields = None
    warnings = []
    for sh in tables.read_workbook(path):
        for r, row in enumerate(sh.rows()):
            strings = [str(x).strip() for x in row]
            if 'Analyte' in strings:
                start = strings.index('Analyte')
                headers = strings[start:]
                if 'Conc (Sample)' in headers and ('Std. Dev.' in headers or 'RSD' in headers):
                    fields = headers
            if any('Mean Data' in x for x in strings):
                ordinal += 1
                seq = optional_number(_after(row, 'Seq. No.:'), decimal='dot')
                pos = optional_number(_after(row, 'A/S Pos:'), decimal='dot')
                name = str(_after(row, 'ID:')).strip()
                ident = (int(seq) if seq is not None else ordinal, int(pos) if pos is not None else None,
                         name or f'Position {int(pos)}' if pos is not None else name or f'Entry {ordinal}', seq is None)
            if not strings or not CHANNEL_PATTERN.fullmatch(strings[0]):
                continue
            if ident is None:
                raise ValueError('Summary concentrations precede a sample identity block.')
            if fields is None:
                raise ValueError('Summary column labels missing; refusing to infer concentrations from column numbers.')
            ch = canonical_channel(strings[0])

            def at(c):
                return row[c] if c < len(row) else ''
            ci = fields.index('Conc (Sample)')
            if ci + 1 < len(fields) and fields[ci + 1] == 'Std. Dev.':
                si = ci + 1
            elif 'Std. Dev.' in fields:
                si = fields.index('Std. Dev.')
            else:
                si = None
            ri = fields.index('RSD') if 'RSD' in fields else None
            ui = fields.index('Sample Units') if 'Sample Units' in fields else None
            if ui is None or str(at(ui)).strip() not in ('mg/L', 'mg/l'):
                if optional_number(at(ci), decimal='dot') is not None:
                    raise ValueError('Summary has unsupported units.')
            avg = optional_number(at(ci), decimal='dot')
            item = core.Reading(ident[0], ident[1], ident[2], ch, instrument_mean=avg,
                           instrument_sd=optional_number(at(si), decimal='dot') if si is not None else None,
                           instrument_rsd=optional_number(at(ri), decimal='dot') if ri is not None else None,
                           source=str(path), sequence_inferred=ident[3])
            if 'Conc (Calib)' in fields:
                item.calibration_mean = optional_number(at(fields.index('Conc (Calib)')), decimal='dot')
            if avg is None:
                item.instrument_error = str(at(ci)) or 'No concentration in summary export'
            out.append(item)
    if not out:
        raise ValueError('No supported AVG+STDEV blocks found.')
    if any(x.sequence_inferred for x in out):
        warnings.append('Sequence numbers not exported; original summary-block order retained until a richer source is matched.')
    return Imported(out, warnings, 'PerkinElmer AVG+STDEV workbook')


def parse_average_workbook(path):
    """Wide untouched AVG report, with channel headers and a mg/L units row.
    Edited workbooks are explicitly refused as primary acquisition data.
    """
    pass
    sheets = tables.read_workbook(path)
    for sh in sheets:
        for (r, c), v in sh.cells.items():
            if r < 10 and re.search(r'blank\s*corr|std\s*corr|standard\s*correction', str(v), re.I):
                return Imported([], ['Edited AVG workbook: available for comparison, not used as raw measurement source.'],
                                'Edited calculation workbook', True)
    sh = sheets[0]
    head = None
    channels = {}
    warnings = []
    for r in range(min(sh.nrows, 15)):
        cand = {}
        for c, v in enumerate(sh.row(r)):
            try:
                cand[c] = canonical_channel(v)
            except ValueError:
                pass
        if cand:
            head = r
            channels = cand
            break
    if head is None:
        raise ValueError('No wavelength columns in AVG workbook.')
    if any(str(sh.cell(head + 1, c)).strip().lower() != 'mg/l' for c in channels):
        raise ValueError('AVG units row does not give mg/L for every recognized channel.')
    # The instrument writes numbers, not formulas: a formula among the concentrations means the workbook was
    # edited, whatever its labels say (F11)
    formulas = sorted((r, c) for (r, c) in sh.formulas if r >= head + 2 and c in channels)
    if formulas:
        r, c = formulas[0]
        letters, n = '', c + 1
        while n:
            n, rest = divmod(n - 1, 26)
            letters = chr(65 + rest) + letters
        return Imported([], [f'Edited AVG workbook: cell {letters}{r + 1} and {len(formulas) - 1} other concentration cell(s) '
                             'hold a formula, so the values are not the instrument\'s own; available for comparison, not '
                             'used as raw measurement source.' if len(formulas) > 1 else
                             f'Edited AVG workbook: cell {letters}{r + 1} holds a formula, so the values are not the '
                             'instrument\'s own; available for comparison, not used as raw measurement source.'],
                        'Edited calculation workbook', True)
    out = []
    seq = 0
    for r in range(head + 2, sh.nrows):
        name = str(sh.cell(r, 0)).strip()
        if not name:
            continue
        if re.search(r'LOQ|LOD|pref\.|waveleng', name, re.I):
            break
        seq += 1
        for c, ch in channels.items():
            val = sh.cell(r, c)
            avg = optional_number(val, decimal='dot')
            out.append(core.Reading(seq, None, name, ch, instrument_mean=avg, source=str(path), sequence_inferred=True,
                               instrument_error='' if avg is not None else str(val) or 'Unavailable concentration'))
    if not out:
        raise ValueError('No sample rows in AVG workbook.')
    warnings.append('AVG contains no autosampler positions/replicates: sequence uses original row order; SD is unavailable without a summary export.')
    if any(' unknown' in ch for ch in channels.values()):
        warnings.append('Legacy channels omit axial/radial view; left UNKNOWN, not inferred from a modern method.')
    return Imported(out, warnings, 'PerkinElmer wide AVG workbook')


# --------------------------------------------------------------------------
# Autosampler maps
# --------------------------------------------------------------------------

def parse_autosampler(path):
    """Read an autosampler CSV, or an Excel sheet with repeated ordinal/position/name blocks.

    CSV must have explicit position and sample_id/name headings. Never interpret
    the worksheet's first ordinal column as the actual A/S position.
    """
    mapping = {}
    warnings = []
    if Path(path).suffix.lower() == '.csv':
        reader = csv.DictReader(io.StringIO(decode_file(path)))
        headers = {str(h).strip().casefold().replace(' ', '_'): h for h in (reader.fieldnames or [])}
        poscol = next((headers[k] for k in ('position', 'autosampler_position', 'as_position', 'a/s_position') if k in headers), None)
        namecol = next((headers[k] for k in ('sample_id', 'sample_name', 'name', 'sample') if k in headers), None)
        if poscol is None or namecol is None:
            raise ValueError('Autosampler CSV must have position and sample_id (or sample_name) columns.')
        for index, row in enumerate(reader, 2):
            position = optional_number(row.get(poscol), decimal='dot')
            if position is None or position < 1 or position != int(position):
                raise ValueError(f'Autosampler CSV row {index} has an invalid position.')
            pos = int(position)
            name = str(row.get(namecol) or '').strip()
            if not name:
                raise ValueError(f'Autosampler CSV row {index} has a missing sample name.')
            if pos in mapping and mapping[pos] != name:
                raise ValueError(f'Autosampler position {pos} has conflicting sample names.')
            mapping[pos] = name
        if not mapping:
            raise ValueError('Autosampler CSV contains no mapping rows.')
        return mapping, warnings
    for sh in tables.read_workbook(path):
        for r in range(sh.nrows):
            row = sh.row(r)
            for c in range(len(row) - 2):
                a, b, name = row[c:c + 3]
                ai = optional_number(a, decimal='dot')
                bi = optional_number(b, decimal='dot')
                if ai is None or bi is None or ai != int(ai) or bi != int(bi) or bi < 1:
                    continue
                if not isinstance(name, str) or not name.strip() or optional_number(name) is not None:
                    continue
                pos = int(bi)
                text = name.strip()
                if pos in mapping and mapping[pos] != text:
                    raise ValueError(f'Autosampler position {pos} has conflicting sample names in {Path(path).name}.')
                mapping[pos] = text
    if not mapping:
        raise ValueError('No [ordinal, autosampler position, sample name] blocks found.')
    return mapping, warnings


# --------------------------------------------------------------------------
# Standard compositions
# --------------------------------------------------------------------------

def _alias_regex(alias):
    """Token-bounded, separator-tolerant pattern for a documented alias.

    ``AB-012345`` matches ``AB012345`` and ``ab 012345``; ``CMS-1`` does NOT
    match ``CMS-10``; ``Multi 5`` does NOT match ``Multi 50``.
    """
    pieces = re.findall(r'[A-Za-z]+|\d+', alias)
    if not pieces:
        return None
    body = r'[\s\-_./]*'.join(re.escape(p) for p in pieces)
    return re.compile(r'(?<![A-Za-z0-9])' + body + r'(?![A-Za-z0-9])', re.I)


def standard_group_matches(prefix, library):
    """The standard groups of the method library whose names match the start of a standard's name."""
    hits = []
    for rec in library.get('standard_groups', []):
        for alias in rec.get('aliases', []):
            rx = _alias_regex(alias)
            if rx is not None and rx.search(prefix):
                hits.append(rec)
                break
    return hits


STANDARD_LEVEL_RE = re.compile(r'(?<![\d.,])(\d+(?:[.,]\d+)?)\s*(?:ppm|mg\s*/\s*l)\b', re.I)


def standard_scope(name, library=None):
    """Resolve only explicit element names or the standard groups of the method library."""
    m = STANDARD_LEVEL_RE.search(name)
    prefix = name[:m.start()].strip() if m else name
    # 'K 1 ppm' explicitly names the K-specific preparation, not all constituents
    # of the multi-element stock from which the solution may have been prepared.
    direct = re.fullmatch(r'([A-Z][a-z]?)(?:\s*\+\s*[A-Z][a-z]?)*', prefix)
    if direct:
        return ','.join(re.findall(r'[A-Z][a-z]?', prefix)), {}, 'explicit sample label'
    parens = re.findall(r'\(([A-Z][a-z]?(?:\s*\+\s*[A-Z][a-z]?)*)\)', prefix)
    if parens:
        return ','.join(re.findall(r'[A-Z][a-z]?', parens[-1])), {}, 'explicit element in label'
    lib = library or methods.load_library()
    candidates = standard_group_matches(prefix, lib)
    if len(candidates) == 1:
        rec = candidates[0]
        return ','.join(rec['elements']), dict(rec.get('nominal_multipliers', {})), rec.get('source', 'standard group of the method library')
    if len(candidates) > 1:
        return '?', {}, 'Label matches more than one documented standard group: ' + ', '.join(c['name'] for c in candidates)
    return '?', {}, 'Unrecognized standard composition; enter its verified composition.'


# --------------------------------------------------------------------------
# CSV/PDF comparison
# --------------------------------------------------------------------------

def _tol(decimals, fallback=0.0011):
    if decimals is None:
        return fallback
    return 0.5 * 10 ** (-decimals) + 1e-12


def compare_replicate_sources(primary, secondary, precision=None, *, primary_name='CSV', secondary_name='PDF'):
    """Independent comparison of two exports of (supposedly) the same run.

    Tolerances follow the secondary report's printed decimals (half a unit in
    the last printed place); without that information a 0.0011 mg/L absolute
    tolerance is used. Categories are kept separate so a high overlap with a
    small secondary report is never presented as complete agreement.
    """
    precision = precision or {}
    a = {(x.sequence, x.channel): x for x in primary}
    b = {(x.sequence, x.channel): x for x in secondary}
    overlap = sorted(set(a) & set(b))
    only_primary = sorted(set(a) - set(b))
    only_secondary = sorted(set(b) - set(a))
    cats = {k: [] for k in ('coverage', 'identity', 'replicate_counts', 'replicate_values',
                            'summary_statistics', 'error_states', 'acquisition_time')}
    checked_values = 0
    both_errors = 0
    identity_conflicts = 0
    time_conflicts = time_checked = 0
    for key in overlap:
        x, y = a[key], b[key]
        prec = precision.get(key, {})
        ident = []
        if x.position != y.position:
            ident.append(f'autosampler position {x.position} vs {y.position}')
        if normalized_name(x.sample_id) != normalized_name(y.sample_id):
            ident.append(f'sample ID "{x.sample_id}" vs "{y.sample_id}"')
        if ident:
            identity_conflicts += 1
            cats['identity'].append(f'{key}: ' + '; '.join(ident))
        if bool(x.instrument_error) != bool(y.instrument_error):
            cats['error_states'].append(f'{key}: {primary_name} {"error" if x.instrument_error else "valid"} '
                                        f'vs {secondary_name} {"error" if y.instrument_error else "valid"}')
        nx = x.exported_replicate_count or len(x.replicates)
        ny = y.exported_replicate_count or len(y.replicates)
        if x.instrument_error and y.instrument_error and not x.replicates and not y.replicates:
            # Both exports agree the record failed. The PDF prints ONE line for a
            # saturated record ("Saturated in preshot (code 2)") where the CSV has
            # one row per attempt (observed for all 257/123/61 such records in
            # the 16/17/18 Sept 2026 runs); attempt counts are not comparable.
            both_errors += 1
        elif nx != ny or len(x.replicates) != len(y.replicates):
            cats['replicate_counts'].append(f'{key}: {primary_name} {len(x.replicates)}/{nx} vs '
                                            f'{secondary_name} {len(y.replicates)}/{ny} (values/attempts)')
        elif x.replicates:
            decs = prec.get('replicates') or [None] * len(y.replicates)
            for idx, (v1, v2, d) in enumerate(zip(x.replicates, y.replicates, decs), 1):
                checked_values += 1
                if abs(v1 - v2) > _tol(d):
                    cats['replicate_values'].append(f'{key} replicate {idx}: {primary_name} {v1:.8g} vs {secondary_name} {v2:.8g}')
        for attr, pkey, fb in (('instrument_mean', 'mean', 0.0011), ('instrument_sd', 'sd', 0.00011), ('instrument_rsd', 'rsd', 0.011)):
            av, bv = getattr(x, attr), getattr(y, attr)
            label = attr.replace('instrument_', '')
            if (av is None) != (bv is None):
                if not (x.instrument_error and y.instrument_error):
                    cats['summary_statistics'].append(f'{key}: {label} present only in '
                                                      f'{primary_name if av is not None else secondary_name}')
            elif av is not None and abs(av - bv) > _tol(prec.get(pkey), fb):
                cats['summary_statistics'].append(f'{key}: {label} {primary_name}={av:.8g}, {secondary_name}={bv:.8g}')
        tx = [_time_text(t) for t in x.replicate_times]
        ty = [_time_text(t) for t in y.replicate_times]
        if tx and ty and len(tx) == len(ty):
            time_checked += 1
            if tx != ty:
                time_conflicts += 1
                if len(cats['acquisition_time']) < 200:
                    cats['acquisition_time'].append(f'{key}: replicate times differ ({tx[0]} vs {ty[0]})')
    if only_primary:
        cats['coverage'].append(f'{len(only_primary)} of {len(a)} {primary_name} sequence/channel records are absent from the '
                                f'{secondary_name} (e.g. {only_primary[0]}). The {secondary_name} does not cover the complete run.')
    if only_secondary:
        cats['coverage'].append(f'{len(only_secondary)} {secondary_name} records are absent from the {primary_name} '
                                f'(e.g. {only_secondary[0]}).')
    different_run = (not overlap or identity_conflicts >= max(1, 0.5 * len(overlap))
                     or (time_checked >= 2 and time_conflicts >= 0.5 * time_checked))
    summary = {
        'primary_records': len(a), 'secondary_records': len(b), 'overlap': len(overlap),
        'coverage_of_primary': round(len(overlap) / len(a), 6) if a else 0.0,
        'replicate_values_checked': checked_values, 'acquisition_times_checked': time_checked,
        'matching_error_records': both_errors,
        'different_run': bool(different_run),
        'counts': {k: len(v) for k, v in cats.items()},
        'details': {k: v[:200] for k, v in cats.items()},
    }
    summary['agreement'] = (not different_run and not any(summary['counts'].values()))
    return summary


def comparison_notes(summary, secondary_label):
    """Notes that summarise the comparison of the replicate CSV with the replicate PDF of the same run."""
    c = summary['counts']
    head = (f'PDF cross-check {secondary_label}: covers {summary["overlap"]} of {summary["primary_records"]} primary '
            f'sequence/channel records ({summary["coverage_of_primary"]:.1%}); {summary["replicate_values_checked"]} replicate values '
            f'and {summary["acquisition_times_checked"]} acquisition-time lists checked; {summary.get("matching_error_records", 0)} records are '
            f'instrument errors in both exports. '
            + ('All checked categories agree.' if summary['agreement'] else
               'Discrepancies: ' + ', '.join(f'{k.replace("_", " ")} {v}' for k, v in c.items() if v) + '.'))
    notes = [head]
    for cat, items in summary['details'].items():
        for item in items[:10]:
            notes.append(f'CSV/PDF discrepancy [{cat.replace("_", " ")}]: {item}')
        if summary['counts'][cat] > 10:
            notes.append(f'CSV/PDF discrepancy [{cat.replace("_", " ")}]: and {summary["counts"][cat] - 10} more.')
    return notes


# --------------------------------------------------------------------------
# One-run import
# --------------------------------------------------------------------------

def classify_workbook(path):
    """Say what an Excel file is, by its content (never by its name).

    'summary'     AVG+STDEV report (means and SDs per sample and line)
    'average'     untouched wide AVG report (means per sample and line)
    'edited'      a workbook with corrections or formulas added by someone: not instrument data
    'unknown'     anything else
    """
    for parser, kind in ((parse_summary_workbook, 'summary'), (parse_average_workbook, 'average')):
        try:
            got = parser(path)
        except Exception:
            continue
        if getattr(got, 'processed', False):
            return 'edited'
        if got.readings:
            return kind
    return 'unknown'


def load_run_files(paths, *, prefer='auto', autosampler_path=None, details=None, session=None, names=None,
                   profile=None):
    """Import ONE run. Source selection is explicit, sidecars are cross-checked.
    Native CSV > PDF > summary > untouched AVG. Related files are not added as
    extra replicates. Multiple primary candidates need an explicit choice.

    ``details`` (optional dict) receives the structured CSV/PDF comparison.
    """
    pass
    files = [str(Path(p)) for p in paths if Path(p).is_file() and not Path(p).name.startswith(('._', '~$'))]
    sidecars = [p for p in files if (autosampler_path and Path(p) == Path(autosampler_path)) or 'autosampler' in Path(p).stem.casefold()]
    measurement_files = [p for p in files if p not in sidecars]
    databases = [p for p in measurement_files if winlab_db.is_instrument_database(p)]
    if len(databases) > 1:
        raise ValueError('Choose one instrument database (results.mdb), not several.')
    if databases:
        measurement_files = databases                       # the database replaces the exported files
    csvs = [p for p in measurement_files if Path(p).suffix.lower() in ('.csv', '.txt')]
    pdfs = []
    for p in measurement_files:
        if Path(p).suffix.lower() != '.pdf':
            continue
        kind = classify_pdf(p)
        if kind == 'replicate' or (kind == 'unknown' and re.search(r'replicat|\brep\b', Path(p).stem, re.I)):
            pdfs.append(p)
    summaries = [p for p in measurement_files if Path(p).suffix.lower() in ('.xls', '.xlsx') and re.search(r'avg.*std|average.*std', Path(p).name, re.I)]
    averages = [p for p in measurement_files if Path(p).suffix.lower() in ('.xls', '.xlsx') and p not in summaries and re.search(r'\bavg\b|cross.?table', Path(p).name, re.I)]
    spreadsheet_problems, vendors = [], []
    for p in measurement_files:
        if vendor_exports.is_spreadsheet_ml(p):
            vendors.append(p)                  # an Excel 2003 XML workbook, such as a Qtegra XML export
            continue
        if Path(p).suffix.lower() in _SPREADSHEET and p not in summaries and p not in averages:
            kind = classify_workbook(p)
            if kind == 'summary':
                summaries.append(p)
            elif kind == 'average':
                averages.append(p)
            elif kind == 'edited':
                spreadsheet_problems.append(f'{Path(p).name}: this workbook holds corrected or edited results, not instrument readings.')
            else:
                vendors.append(p)              # perhaps the export of another instrument (read below)
    errors = list(spreadsheet_problems)
    imported = None
    primary = None
    name_notes = []
    precision_by_path = {}
    groups = [('database', databases), ('csv', csvs), ('pdf', pdfs), ('summary', summaries), ('average', averages),
              ('vendor', vendors)]
    unknown_layout = None
    if prefer != 'auto':
        groups = sorted(groups, key=lambda pair: pair[0] != prefer)
    for kind, candidates in groups:
        successful = []
        for path in candidates:
            try:
                if kind == 'database':
                    if session is None:
                        days = winlab_db.instrument_sessions(path)
                        if len(days) != 1:
                            raise ValueError('The instrument database holds more than one day. Choose the day to import (on the command line: --day).')
                        session = days[0]['key']
                    got = winlab_db.read_instrument_session(path, session)
                    name_notes = winlab_db.apply_name_edits(got.readings, names)
                    if details is not None:
                        details['instrument_session'] = got.session
                        if name_notes:
                            details['sample_names'] = {str(r.sequence): r.sample_id for r in got.readings
                                                       if r.instrument_sample_id}
                elif kind == 'csv':
                    with open(path, 'rb') as peek:
                        first = peek.read(800).decode('utf-8', errors='replace')
                    header = first.splitlines()[0].casefold() if first.splitlines() else ''
                    if 'Seq. No.' in first:
                        got = parse_crystal_csv(path)
                    elif profile is None and all(k in header for k in ('sequence', 'sample_id', 'channel')):
                        got = Imported(core.parse_normalized_csv(path), [], 'Plasmatti normalized CSV')
                    else:
                        got = vendor_exports._vendor_import(path, profile, details)
                elif kind == 'vendor':
                    got = vendor_exports._vendor_import(path, profile, details)
                elif kind == 'pdf':
                    prec = {}
                    got = Imported(parse_perkinelmer_replicate_pdf(path, precision=prec), [], 'PerkinElmer replicate PDF')
                    precision_by_path[path] = prec
                elif kind == 'summary':
                    got = parse_summary_workbook(path)
                else:
                    got = parse_average_workbook(path)
                if got.processed:
                    errors.extend(got.warnings)
                    continue
                if got.readings:
                    successful.append((path, got))
            except vendor_exports.VendorLayoutUnknown as exc:
                unknown_layout = unknown_layout or exc
                errors.append(str(exc))
            except Exception as exc:
                errors.append(f'{Path(path).name}: {exc}')
        if len(successful) > 1:
            unique = {core.checksum(p) for p, g in successful}
            if len(unique) > 1:
                raise ValueError(f'Multiple {kind} sources found. Select one run/source explicitly: ' + ', '.join(Path(p).name for p, g in successful))
        if successful:
            primary, imported = successful[0]
            break
    if imported is None:
        if unknown_layout is not None:
            raise unknown_layout               # the program window then asks the user to describe the columns
        raise ValueError('No readable measurement file.\n' + '\n'.join(errors[:12]))
    notes = [f'Primary source: {Path(primary).name} [{imported.source_format}]'
             + (f', day "{imported.session["name"]}"' if getattr(imported, 'session', None) else '') + '.'] + imported.warnings
    if (primary in summaries or primary in averages) and not any(
            r.calibration_mean is not None for r in imported.readings):
        notes.append(EXCEL_BASIS_NOTE)
    elif imported.vendor:
        with_mean = [r for r in imported.readings if r.instrument_mean is not None and not r.instrument_error]
        missing = sum(r.calibration_mean is None for r in with_mean)
        if missing == len(with_mean):
            notes.append(VENDOR_BASIS_NOTE)
        elif missing:
            notes.append(BASIS_NOTE_START + f'the export has no concentration in the measured solution for {missing} of '
                         f'{len(with_mean)} measurements, so for these Plasmatti could not check that the instrument did '
                         'not already apply a dilution or a weight.')
    elif imported.source_format != 'Plasmatti normalized CSV':
        # Plasmatti's own normalized CSV (the anonymized demo) has no Conc (Calib) by design.
        with_mean = [r for r in imported.readings if r.instrument_mean is not None and not r.instrument_error]
        missing = sum(r.calibration_mean is None for r in with_mean)
        if missing:
            notes.append(basis_note(missing, len(with_mean)))
    records = imported.readings
    comparisons = []
    if primary in csvs and pdfs:
        for pdf_path in pdfs:
            try:
                prec = {}
                pdf_records = parse_perkinelmer_replicate_pdf(pdf_path, precision=prec)
            except Exception as exc:
                notes.append(f'PDF cross-check FAILED for {Path(pdf_path).name}: {exc}. The CSV remains the sole measurement source; review before reporting.')
                comparisons.append({'secondary': Path(pdf_path).name, 'failed': str(exc)})
                continue
            summary = compare_replicate_sources(records, pdf_records, prec)
            summary['secondary'] = Path(pdf_path).name
            if summary['different_run']:
                raise ValueError('Selected PDF and CSV do not appear to represent the same analytical run '
                                 f'({summary["overlap"]} shared records; identity conflicts {summary["counts"]["identity"]}; '
                                 f'time conflicts {summary["counts"]["acquisition_time"]}). '
                                 'Please import the matching pair, or remove the optional PDF.')
            comparisons.append(summary)
            notes.extend(comparison_notes(summary, Path(pdf_path).name))
    if details is not None:
        details['comparisons'] = comparisons
    identity = {}
    for x in records:
        key = (x.position, x.channel) if x.position is not None else None
        if key is not None:
            identity.setdefault(key, []).append(x)
    for path in summaries:
        if path == primary:
            continue
        try:
            side = parse_summary_workbook(path)
        except Exception as exc:
            notes.append(f'Summary not read: {Path(path).name}: {exc}')
            continue
        matched = conflicts = unmatched = other_name = 0
        conflict_text = []
        staged = []
        for src in side.readings:
            matches = identity.get((src.position, src.channel), []) if src.position is not None else []
            if len(matches) != 1:
                unmatched += 1
                continue
            dest = matches[0]
            if not src.sequence_inferred and src.sequence != dest.sequence:
                unmatched += 1
                continue
            if not src.sample_id.startswith(('Position ', 'Entry ')) and normalized_name(src.sample_id) not in {
                    normalized_name(dest.sample_id), normalized_name(dest.mapped_sample_id or dest.sample_id)}:
                # The workbook names a different sample at this position: not the same measurement.
                unmatched += 1
                other_name += 1
                continue
            staged.append((src, dest))
        name = Path(path).name
        if len(side.readings) == 0 or len(staged) < 0.5 * len(side.readings):
            # Not this run's summary (or unusable): never attach it, never block the import.
            notes.append(f'{name}: only {len(staged)} of {len(side.readings)} summary records match this run '
                         '(positions/channels/sequence); ignored as a cross-check. Check that it belongs to this run.')
            comparisons.append({'secondary': name, 'kind': 'summary', 'ignored':
                                f'does not match this run ({len(staged)} of {len(side.readings)} records)'})
            continue
        for src, dest in staged:
            for key in ('instrument_mean', 'instrument_sd', 'instrument_rsd'):
                old, new = getattr(dest, key), getattr(src, key)
                if old is not None and new is not None and not math.isclose(old, new, rel_tol=1e-8, abs_tol=1e-10):
                    conflicts += 1
                    text = f'sequence {dest.sequence} {dest.channel} {key}: primary {old}; {name} {new}'
                    conflict_text.append(text)
                    dest.import_notes.append(f'Summary conflict {key}: primary {old}; {name} {new}. Primary retained.')
                # A value missing in the replicate file is never taken from the workbook: the workbook
                # only cross-checks, it never supplies a number to the calculation.
            dest.summary_source = path
            matched += 1
        notes.append(f'{name}: cross-check only, not used in the calculation: {matched} measurements compared, '
                     f'{conflicts} differing values (the replicate file is used); {unmatched} not matched'
                     + (f', of which {other_name} with a different sample name at the same position' if other_name else '')
                     + '.')
        comparisons.append({'secondary': name, 'kind': 'summary', 'overlap': matched, 'primary_records': len(records),
                            'counts': {'summary_statistics': conflicts}, 'details': {'summary_statistics': conflict_text[:50]},
                            'unmatched': unmatched, 'agreement': conflicts == 0})
    for p in sidecars:
        if Path(p).suffix.lower() in ('.xls', '.xlsx', '.csv'):
            mapping, _ = parse_autosampler(p)
            filled = conflicts = 0
            for rec in records:
                if rec.position not in mapping:
                    continue
                mapname = mapping[rec.position]
                rec.mapped_sample_id = mapname
                if rec.sample_id.startswith(('Position ', 'Entry ')):
                    rec.sample_id = mapname
                    filled += 1
                elif normalized_name(rec.sample_id) != normalized_name(mapname):
                    conflicts += 1
            measured_positions = {rec.position for rec in records if rec.position is not None}
            matched_positions = measured_positions & set(mapping)
            if len(matched_positions) < len(measured_positions):
                notes.append(f'AUTOSAMPLER REVIEW: {len(matched_positions)}/{len(measured_positions)} '
                             'measured positions matched the mapping. Unmapped sample names require review.')
            differing = len({rec.sequence for rec in records if rec.mapped_sample_id and normalized_name(rec.sample_id) != normalized_name(rec.mapped_sample_id)})
            notes.append(f'{Path(p).name}: {len(mapping)} mapped positions; {len(matched_positions)} matched instrument positions; '
                         f'{filled} unnamed records resolved; {differing} measurement(s) whose autosampler label differs from the '
                         'instrument label (both retained; identification checks whether they are equivalent).')
    notes.extend(name_notes)
    if not sidecars and records:
        notes.append('No autosampler file was supplied: sample identities are the labels the instrument recorded.')
    if errors:
        notes.extend('Source note: ' + e for e in errors[:12])
    return records, notes


def check_sample_names(records, has_map):
    """Refuse a run whose samples cannot be named. An autosampler file is optional only
    when the measurement files carry the sample labels themselves."""
    if not records:
        return
    placeholders = {r.sequence for r in records if r.sample_id.startswith(('Position ', 'Entry '))}
    total = len({r.sequence for r in records})
    if has_map:
        if not any(r.mapped_sample_id for r in records):
            raise ValueError('No autosampler position matches the measurements. Choose the autosampler file of this run.')
    elif total and len(placeholders) > 0.5 * total:
        raise ValueError('These measurement files do not contain sample names. Choose the autosampler file of this run.')


def _name_is(path, pattern):
    return re.search(pattern, Path(path).stem, re.I) is not None


_SPREADSHEET = ('.xls', '.xlsx', '.xlsm')


def discover_run_files(chosen, include_pdf=False):
    """Find the other files of ONE run beside the file(s) the analyst chose.

    Nothing is guessed: a kind of file is proposed only when exactly one file in
    the same folder carries its name pattern (and, for the autosampler map,
    parses as a position map).  The result is a proposal; the identity of every
    file is still checked on import.  Returns a dict with ``replicates`` (CSV /
    PDF paths), ``autosampler``, ``summary`` (AVG+STDEV workbook or ''), and
    ``notes`` (what was found or left to the analyst).  A replicate PDF beside a
    CSV is only reported unless ``include_pdf`` (reading a long PDF takes about a
    minute, so adding it is the analyst's choice).
    """
    chosen = [Path(p) for p in chosen]
    out = {'replicates': [str(p) for p in chosen if p.suffix.lower() in ('.csv', '.txt', '.pdf') + _SPREADSHEET],
           'autosampler': '', 'summary': '', 'notes': []}
    if not chosen or len({p.parent.resolve() for p in chosen}) != 1:
        return out
    folder = chosen[0].parent
    try:
        files = sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith(('._', '~$')))
    except OSError:
        return out
    have = {p.suffix.lower() for p in chosen}
    for ext in ('.csv', '.pdf'):
        if ext in have:
            continue
        if ext == '.pdf':
            cand = [p for p in files if p.suffix.lower() == '.pdf' and p not in chosen and
                    (classify_pdf(p) == 'replicate' or (classify_pdf(p) == 'unknown' and _name_is(p, r'replicat')))]
        else:
            cand = [p for p in files if p.suffix.lower() == '.csv' and p not in chosen and classify_csv(p) == 'replicate']
        if len(cand) == 1 and (include_pdf or ext != '.pdf'):
            out['replicates'].append(str(cand[0]))
            out['notes'].append(f'Also found {cand[0].name} (used as an independent cross-check).')
        elif len(cand) == 1:
            out['pdf_available'] = str(cand[0])
            out['notes'].append(f'{cand[0].name} is also here: add it with "Choose measurement file" for an independent '
                                'cross-check (reading a long PDF takes about a minute).')
        elif len(cand) > 1:
            out['notes'].append(f'{len(cand)} possible replicate {ext[1:].upper()} files; none chosen automatically.')
    out['replicates'].sort(key=lambda p: Path(p).suffix.lower() != '.csv')
    maps = [p for p in files if p.suffix.lower() in _SPREADSHEET + ('.csv',) and p not in chosen and
            (_name_is(p, r'auto.?sampler') or _name_is(p, r'(?:^|\W)(?:a.?s.?list|sample.?list)(?:\W|$)'))]
    valid = []
    for cand in maps:
        try:
            mapping, _ = parse_autosampler(cand)
        except Exception:
            continue
        if mapping:
            valid.append(cand)
    if len(valid) == 1:
        out['autosampler'] = str(valid[0])
        out['notes'].append(f'Autosampler file: {valid[0].name}.')
    elif len(valid) > 1:
        out['notes'].append('More than one autosampler file in this folder; choose it manually.')
    sums = [p for p in files if p.suffix.lower() in _SPREADSHEET and p not in chosen and
            _name_is(p, r'(?:avg|average).*(?:std|stdev|sd)')]
    if len(sums) == 1:
        out['summary'] = str(sums[0])
        out['notes'].append(f'Also found {sums[0].name} (AVG+STDEV; compared with the replicates, never added to them).')
    elif len(sums) > 1:
        out['notes'].append(f'{len(sums)} AVG+STDEV workbooks in this folder; none used automatically.')
    return out


def apply_method_source(project):
    """Set preference order and limits for the measured lines: from the master table (default)
    or from the run's own method table recognised from the file names and lines."""
    pass
    lib = methods.load_library()
    day = (project.source_comparison or {}).get('instrument_session') or {}
    names = list(project.source_paths) + [f'instrument method ({m})' for m in day.get('methods', [])]
    outcome, method = recognition.recognize_method(names, project.channels, lib)
    project.method_recognition = outcome
    master = methods.master_record(lib)
    if project.settings.method_source == 'master' and master is not None:
        methods.apply_master(project, master, outcome, method)
    elif method is not None:
        evidence = list(outcome.get('evidence', []))
        message = outcome.get('message', '')
        status = outcome['status']
        methods.replace_method(project, methods.library_channels(method), label=method.get('label', ''), source=method.get('source', ''),
                       sha256=method.get('sha256', ''), status=status, message=message,
                       issues=method.get('issues', []), evidence=evidence)
        project.method_recognition.update({k: v for k, v in outcome.items() if k not in ('status', 'label', 'source', 'message', 'evidence')})
        project.decision_log[-1]['action'] = 'method_recognized_automatically'
    else:
        project.method_notes = ['METHOD RECOGNITION: ' + outcome['message']]


def configure_project(project):
    """Automatically recognize the method and the sample type evidence.

    Role and standard identification is done by the single identification
    service in plasmati_automation (called by make_project).
    """
    apply_method_source(project)
    labels = set()
    for folder in {Path(p).parent.name for p in project.source_paths}:
        for label in re.findall(r'\(([^)]+)\)', folder):
            if label.strip().lower() in ('liquid', 'solid'):
                labels.add(label.strip().title())
    if len(labels) == 1:
        kind = labels.pop()
        project.settings.sample_type = kind
        project.settings.sample_type_source = f'run folder label "({kind.lower()})"'
    elif len(labels) > 1:
        project.method_notes.append('Run folder labels disagree about liquid/solid; sample type requires confirmation.')
    return project
