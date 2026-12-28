"""The data model and every calculation: replicates, blanks, standards, wavelength choice and results."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from datetime import timezone
from pathlib import Path
from statistics import mean
from statistics import median
from statistics import stdev
from typing import Any
from typing import Dict
from typing import List
from typing import Optional
from typing import Sequence
from typing import Tuple
import contextlib
import copy
import csv
import hashlib
import math
import os
import re


# Plasmatti numerical core.
#
# The core deliberately contains no GUI logic. It is intended for transparent,
# reviewable ICP-OES post-acquisition processing (NOT instrument calibration).
# Raw measurements are never overwritten. No unknown reporting limit is invented.
#
# The calculation rules (see docs/CALCULATION_RULES.md):
# channel score = mean of four absolute blank-corrected standard deviations;
# preference 1 retained within 10 % of preference 2; Grubbs' test (95 %) on
# outlying replicates; linear sample-blank and standard-response
# interpolation on the original acquisition sequence; low/high branch chosen
# from the self-consistent final solution concentration with threshold
# high/2; corrected SD = SD / |factor|; dilution and mass/volume conversion.

APP_NAME = 'Plasmatti'
APP_VERSION = '1.0.0'

APP_DEVELOPER_TEXT = ('Plasmatti was developed by the Laboratory of High Temperature Processes and Materials '
                      'at \u00c5bo Akademi University, Finland.')
APP_WEB = 'https://github.com/FJH92/Plasmatti'
APP_PAPER_TITLE = 'Plasmatti: An open-source desktop application for automated processing of ICP-OES data'
# Plain-text citation (export files) and rich text (screen). Update when the paper is published.
APP_CITATION_TEXT = ('Farzad Jafarihonar, Luis Bezerra and Emil Vainio, '
                     f'\u201c{APP_PAPER_TITLE}.\u201d')
APP_CITATION_HTML = ('Farzad Jafarihonar, Luis Bezerra and Emil Vainio, '
                     f'\u201c<b>{APP_PAPER_TITLE}</b>.\u201d')
NO_SD = 'n/a'   # shown instead of a standard deviation when none applies (below limit, blocked)
ROLES = ('Sample', 'Standard', 'Sample blank', 'Standard blank', 'Both blanks', 'Drift solution', 'Ignore')
CHANNEL_RE = re.compile(r'^\s*([A-Z][a-z]?)\s+(\d{3}\.\d{3})\s+((?:axial|radial|unknown)(?: \(line \d{1,2}\))?)\s*$', re.I)
STANDARD_RE = re.compile(r'(?<![\d.,])(\d+(?:[.,]\d+)?)\s*(?:ppm|mg\s*/\s*l)\b', re.I)
GENERIC_ELEMENTS = {
    'Al', 'As', 'B', 'Ba', 'Be', 'Ca', 'Cd', 'Co', 'Cr', 'Cu', 'Fe', 'Hg', 'K', 'Li', 'Mg', 'Mn',
    'Mo', 'Na', 'Ni', 'P', 'Pb', 'S', 'Sb', 'Se', 'Si', 'Sn', 'Sr', 'Ti', 'V', 'Zn', 'Zr'
}

# Result-status categories shared by GUI, CLI and export.
ATTENTION_FLAGS = ('HIGH_RSD', 'HIGH_CORRECTED_RSD', 'NEGATIVE', 'SUMMARY_ONLY', 'MISSING_SD', 'REVIEW', 'ONE_STANDARD', 'OTHER_WAVELENGTH', 'OTHER_BLANK',
                   'DILUTIONS_DIFFER', 'BELOW_BY_TEST')
NOT_CALCULATED = 'Not calculated'          # shown in place of the number
CATEGORY_LABELS = {'ok': 'OK', 'below_limit': 'Below reporting limit',
                   'attention': 'Needs attention', 'blocked': 'Blocked (not calculated)'}


def result_category(flags: Sequence[str]) -> str:
    """'blocked' > 'attention' > 'below_limit' > 'ok'.

    Below-limit results are ordinary reportable outcomes, not failures. A
    below-limit result that ALSO has e.g. HIGH_RSD is 'attention'. A result without
    a limit (MISSING_LOQ, MISSING_LOD, MISSING_DL) is 'ok' unless another flag is set.
    """
    flags = list(flags)
    if 'BLOCKED' in flags:
        return 'blocked'
    if any(f in ATTENTION_FLAGS for f in flags):
        return 'attention'
    if any(f.startswith('BELOW_') for f in flags):
        return 'below_limit'
    return 'ok'


def utc_now() -> str:
    """The current time in UTC as ISO 8601 text, for the decision log."""
    return datetime.now(timezone.utc).isoformat()


def finite_positive(value: float, label: str) -> float:
    """Return `value` as a float; raise ValueError naming `label` if it is missing, not finite or not above zero."""
    if value is None:
        raise ValueError(f'{label} is missing.')
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f'{label} must be a number above 0.')
    return number


def checksum(path: str) -> str:
    """SHA-256 checksum of a file, as hexadecimal text."""
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def split_channel(channel: str) -> Tuple[str, str, str]:
    """Split a wavelength name such as "Ca 317.933 axial" into (element, wavelength, view).

    Raises ValueError when the name does not have that form."""
    m = CHANNEL_RE.fullmatch(channel)
    if not m:
        raise ValueError(f'Invalid analytical channel: {channel!r}')
    return m.group(1).capitalize(), m.group(2), m.group(3).lower()


def percent_rsd(values: Sequence[float]) -> float:
    """Raw RSD = 100 * sample SD (n-1) / |mean|.

    Near-zero mean: if |mean| < 1e-14 the RSD is 0 when SD is also ~0, else
    infinite (documented convention; such a record exceeds any RSD gate).
    """
    if len(values) < 2:
        return math.inf
    s = stdev(values)
    avg = mean(values)
    if abs(avg) < 1e-14:
        return 0.0 if abs(s) < 1e-14 else math.inf
    return 100.0 * s / abs(avg)


def statistics_problem(replicates, average, sd) -> str:
    """What is impossible in the statistics of a measurement, or '': a negative SD, or a mean that is smaller or larger than
    every replicate (more than rounding explains)."""
    if sd is not None and sd < 0:
        return f'The file gives a negative standard deviation ({sd:g}).'
    if average is None or not replicates:
        return ''
    room = 0.01 * max(abs(x) for x in replicates) + 0.0006
    if not min(replicates) - room <= average <= max(replicates) + room:
        return (f'The file gives a mean of {average:.4g}, but its replicates are between {min(replicates):.4g} and '
                f'{max(replicates):.4g}.')
    return ''


@dataclass
class Reading:
    """One measurement of one wavelength, as imported: the replicates and the instrument's mean, SD and RSD in
    mg/L. The fields are described in docs/project_file.md."""
    sequence: int
    position: int
    sample_id: str
    channel: str
    replicates: List[float] = field(default_factory=list)
    instrument_mean: Optional[float] = None
    instrument_sd: Optional[float] = None
    instrument_rsd: Optional[float] = None
    instrument_error: str = ''
    source: str = ''
    acquisition_time: str = ''
    replicate_times: List[str] = field(default_factory=list)
    exported_replicate_count: int = 0
    calibration_mean: Optional[float] = None
    sequence_inferred: bool = False
    mapped_sample_id: str = ''
    summary_source: str = ''
    import_notes: List[str] = field(default_factory=list)
    instrument_sample_id: str = ''      # the instrument's name when the analyst edited it in Plasmatti

    @property
    def element(self) -> str:
        """The element of this reading's wavelength, for example "Ca"."""
        return split_channel(self.channel)[0]

    @property
    def raw_mean(self) -> float:
        """The mean concentration as measured (mg/L): the instrument's mean, else the mean of the replicates.

        Raises ValueError when the instrument reported an error or there is no value."""
        if self.instrument_error:
            raise ValueError(f'{self.sample_id}, {self.channel}: {self.instrument_error}')
        if self.instrument_mean is not None:
            return float(self.instrument_mean)
        if self.replicates:
            return mean(self.replicates)
        raise ValueError(f'{self.sample_id}: {self.channel} has no usable concentration ({self.instrument_error or "not measured"}).')

    @property
    def raw_sd(self) -> Optional[float]:
        """The SD as measured (mg/L): the instrument's SD, else the SD of the replicates; None with one replicate."""
        return self.instrument_sd if self.instrument_sd is not None else (stdev(self.replicates) if len(self.replicates) > 1 else None)


@dataclass
class Assignment:
    """Role and preparation of one measurement (sample, standard, blank, drift solution or ignored), with its
    dilution and, for solids, mass, volume and moisture. The fields are described in docs/project_file.md."""
    sequence: int
    position: int
    sample_id: str
    role: str = 'Sample'
    standard_level: Optional[float] = None
    standard_element: str = '?'  # unresolved; '*' is an explicit all-elements override
    report_name: str = ''
    report: bool = True
    dilution: float = 1.0
    mass_g: Optional[float] = None
    volume_ml: Optional[float] = None
    moisture_pct: Optional[float] = None
    standard_multipliers: Dict[str, float] = field(default_factory=dict)
    scope_source: str = ''
    # Explicit per-element branch choice, only when a reviewer has resolved it.
    standard_overrides: Dict[str, str] = field(default_factory=dict)
    # Replicates excluded by the analyst, per wavelength: {'replicates': [numbers from 1], 'reason': text}.
    replicate_exclusions: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # '' = preparation values are defaults that nobody has confirmed.
    preparation_source: str = ''


@dataclass
class ChannelSetting:
    """Settings of one wavelength: its preference for the element, its limit and where the limit came from, and
    whether the analyst chose or excluded it. The fields are described in docs/project_file.md."""
    channel: str
    preference_order: Optional[int] = None
    dl_mg_l: Optional[float] = None
    dl_mg_kg: Optional[float] = None
    manual_select: bool = False
    enabled: bool = True
    limit_kind: str = 'DL'
    limit_source: str = ''
    limit_source_sha256: str = ''


@dataclass
class RunSettings:
    """Calculation rules and run information. The defaults are the rules described in the README; the fields are
    described in docs/project_file.md."""
    sample_type: str = 'Liquid'
    project: str = ''
    requester: str = ''
    method: str = ''
    rsd_limit: float = 3.0      # not used: kept so that project files of earlier versions still open
    relative_preference_tolerance: float = 0.10
    high_standard_boundary_fraction: float = 0.50
    # True = outlying replicates are tested (Dixon's Q test or Grubbs' test, at most one per result); False = all are kept
    auto_filter: bool = True
    # Preserve higher-precision exported mean/SD when no replicate was removed.
    statistics_basis: str = 'instrument_when_unfiltered'
    # Solid limits: 'sample_specific' = LOQ (mg/L) x final volume / mass x dilution for each sample.
    # 'lab_stored' (a fixed mg/kg value from the table) is kept only to recalculate old saved projects.
    limit_policy: str = 'sample_specific'
    # The limit applies to the measured solution, so it is multiplied by the dilution. 'as_supplied' is kept
    # only to recalculate old saved projects.
    dilution_limit_policy: str = 'scale_with_dilution'
    # Fail visibly when final-result-based branch selection is not unique.
    boundary_policy: str = 'review'
    # '' = the default 'Liquid' has not been confirmed by evidence or analyst.
    sample_type_source: str = ''
    # Solids: 'as_weighed' (default) or 'dry' (uses measured moisture).
    reporting_basis: str = 'as_weighed'
    # Defaults; the alternatives stay selectable.
    # 'two_point': calibration line through the blank (0), the low and the high standard (default):
    #              below the low standard the line through zero, above it the line through both standards.
    # 'single_standard': one standard, chosen by the size of the reading: the low one if the raw mean is at
    #                    most the switch point (high level x high_standard_boundary_fraction), else the high one.
    # 'instrument': no correction: the instrument's concentrations are used as they are, and the blanks and the
    #               standards measured with the samples are only checked.
    correction_model: str = 'two_point'
    # 'grubbs': Grubbs' test at 95 %, two-sided (default; the Analytical Methods Committee, Technical Brief 69 (2015),
    # recommends it in place of Dixon's); 'dixon': Dixon's Q test at 95 %. Either tests one suspect value, only for
    # results at or above the limit.
    replicate_rule: str = 'grubbs'
    # 'calibration': the wavelength whose calibration standards are read back best on the instrument's own line, mean
    #                |back - L| / L x 100 without the blank (default); 'percent' is used when the file has none.
    # 'percent': standards measured with the samples, mean |S - L| / L x 100, with the preference order;
    # 'mg_l': the same with mean |S - L| in mg/L.
    channel_score: str = 'calibration'
    # Reporting unit; '' = mg/L for liquids, mg/kg for solids.
    report_unit: str = ''
    # 'master': preference and limits from the limit table of the library for every run (default);
    # 'method_table': the run's own method table from the library (earlier behavior).
    method_source: str = 'master'


@dataclass
class Result:
    """The result of one sample for one element: the value and SD in the reporting unit and as text, the limit,
    the flags (what needs attention), the marks (information) and the notes that explain the calculation."""
    sequence: int
    position: int
    sample_id: str
    report_name: str
    element: str
    channel: str
    original_mean: float
    corrected_mean_mg_l: Optional[float]
    corrected_sd_mg_l: Optional[float]
    report_value: Optional[float]
    report_sd: Optional[float]
    units: str
    reported: str
    sd_display: str
    dl: Optional[float]
    rsd_initial: float
    rsd_final: float
    n_initial: int
    n_kept: int
    kept_indices: List[int]
    rejected_indices: List[int]
    raw_replicates: List[float]
    corrected_replicates_mg_l: List[float]
    blank: Optional[float]
    standard_factor: Optional[float]
    standard_level: Optional[float]
    applied_dilution: float
    status: str
    notes: List[str] = field(default_factory=list)
    flags: List[str] = field(default_factory=list)
    limit_kind: str = 'DL'
    limit_policy: str = ''
    statistics_basis: str = ''
    corrected_rsd: Optional[float] = None
    source: str = ''
    category: str = ''
    # Solids only: solution concentration in the measured digest (mg/L,
    # including the additional dilution), shown in the mg/L block of the report.
    solution_value: Optional[float] = None
    solution_sd: Optional[float] = None
    solution_limit: Optional[float] = None
    solution_reported: str = ''
    solution_sd_display: str = ''
    low_candidate_mg_l: Optional[float] = None
    high_candidate_mg_l: Optional[float] = None
    regime_threshold_mg_l: Optional[float] = None
    mass_used_g: Optional[float] = None
    volume_ml: Optional[float] = None
    # Two-point line  y = a × C + b  (a = cal_slope, b = cal_intercept, mg/L)
    correction_model: str = ''
    cal_slope: Optional[float] = None
    cal_intercept: Optional[float] = None
    solution_mg_l: Optional[float] = None          # C in the measured solution (before dilution)
    replicate_rule: str = ''
    # Information marks (they do not change the category): 'ABOVE_RANGE' (above the highest standard, ↑)
    # 'STANDARD_OFF' (a standard of this result reads more than 10 % from its nominal value, †), 'BLANK_OFF' (only
    # without correction: the sample blank is not close to zero, ‡), 'BLANKS_DIFFER' (with a correction: the sample blanks
    # before and after the sample are different, ‡) and 'RECOMMENDED' (the recommended dilution, ★).
    marks: List[str] = field(default_factory=list)
    # The same sample measured at more than one dilution ("LC 27", "LC 27 100x"): the name without the
    # dilution mark, whether this result is the recommended one of the sample, and why.
    dilution_group: str = ''
    dilution_used: Optional[bool] = None
    dilution_note: str = ''


@dataclass
class Analysis:
    """All results of a run, with the wavelength chosen for each element, the scores of all wavelengths, the
    standard checks and the notes of the calculation."""
    results: List[Result] = field(default_factory=list)
    selected_channels: Dict[str, str] = field(default_factory=dict)
    channel_scores: Dict[str, Optional[float]] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)
    calculation_key: str = ''
    preparation: Dict[str, Any] = field(default_factory=dict)
    standard_checks: List[Dict[str, Any]] = field(default_factory=list)
    # How the wavelength of each element was chosen ('calibration', 'check', 'analyst' or 'none'), and the calibration
    # standards read back on the instrument's line for each wavelength (see calibration_readback).
    channel_basis: Dict[str, str] = field(default_factory=dict)
    calibration_scores: Dict[str, Dict[str, Any]] = field(default_factory=dict)


@dataclass
class Project:
    """One run: the imported readings, the role of every measurement, the wavelength settings, the calculation
    rules and the decision log. Saved as the project file (docs/project_file.md)."""
    readings: List[Reading]
    assignments: Dict[int, Assignment]
    channels: Dict[str, ChannelSetting]
    settings: RunSettings = field(default_factory=RunSettings)
    source_paths: List[str] = field(default_factory=list)
    demo: bool = False
    source_warnings: List[str] = field(default_factory=list)
    source_manifest: List[dict] = field(default_factory=list)
    method_recognition: Dict[str, Any] = field(default_factory=dict)
    standards_recognition: Dict[str, Any] = field(default_factory=dict)
    automatic_run: Dict[str, Any] = field(default_factory=dict)

    method_notes: List[str] = field(default_factory=list)
    method_element_order: List[str] = field(default_factory=list)
    source_comparison: Dict[str, Any] = field(default_factory=dict)
    decision_log: List[dict] = field(default_factory=list)
    migration_notes: List[str] = field(default_factory=list)
    extra_fields: Dict[str, Any] = field(default_factory=dict)


def parse_normalized_csv(path: str) -> List[Reading]:
    """Import Plasmatti's documented long-format CSV, with 0 to N replicate columns.

    Supported headers (case insensitive): sequence, position, sample_id,
    channel; either mean_mg_l + sd_mg_l or rep1, rep2 and so on. Numbers use a dot as
    the decimal mark (explicit format; commas only as valid thousands groups).
    """
    for encoding in ('utf-8-sig', 'cp1252'):
        try:
            with open(path, 'r', encoding=encoding, newline='') as f:
                table = [row for row in csv.reader(f) if row]
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError('Unable to decode CSV as UTF-8 or Windows-1252.')
    if len(table) < 2:
        raise ValueError('No rows in normalized CSV.')
    header = [x.strip().lower() for x in table[0]]
    twice = sorted({x for x in header if x and header.count(x) > 1})
    if twice:
        raise ValueError(f'The CSV file has more than one column "{twice[0]}". Keep one of them.')
    for i, row in enumerate(table[1:], start=2):
        if any(x.strip() for k, x in enumerate(row) if k >= len(header) or not header[k]):
            raise ValueError(f'CSV row {i} has a value in a column without a header.')
    rows = [dict(zip(header, row)) for row in table[1:]]

    def num(text):
        return importers.number(text, decimal='dot')
    result = []
    for i, original in enumerate(rows, start=2):
        row = original
        required = ('sequence', 'position', 'sample_id', 'channel')
        if any(not (row.get(k) or '').strip() for k in required):
            raise ValueError(f'CSV row {i}: expected columns sequence, position, sample_id and channel.')
        channel = row['channel'].strip()
        split_channel(channel)
        rep_keys = sorted((k for k in row if re.fullmatch(r'rep\d+', k)), key=lambda k: int(k[3:]))
        given = [k for k in rep_keys if str(row[k] or '').strip()]
        if given != rep_keys[:len(given)] or [int(k[3:]) for k in given] != list(range(1, len(given) + 1)):
            raise ValueError(f'CSV row {i}: a replicate between two others is missing. Write the replicates as rep1, rep2 and so '
                             'on, without a gap.')
        reps = [num(row[k]) for k in given]
        avg = num(row['mean_mg_l']) if (row.get('mean_mg_l') or '').strip() else None
        sd = num(row['sd_mg_l']) if (row.get('sd_mg_l') or '').strip() else None
        error = str(row.get('instrument_error', '') or '').strip()
        if not reps and avg is None and not error:
            raise ValueError(f'CSV row {i}: expected mean_mg_l, rep1, rep2 and so on, or an explicit instrument_error.')
        rsd = num(row['rsd_pct']) if (row.get('rsd_pct') or '').strip() else None
        impossible = statistics_problem(reps, avg, sd)
        if impossible:
            raise ValueError(f'CSV row {i}: {impossible}')
        for k in ('sequence', 'position'):
            if num(row[k]) != int(num(row[k])):
                raise ValueError(f'CSV row {i}: {k} must be a whole number.')
        count = int(num(row['replicate_count'])) if (row.get('replicate_count') or '').strip() else len(reps)
        result.append(Reading(
            sequence=int(num(row['sequence'])), position=int(num(row['position'])),
            sample_id=row['sample_id'].strip(), channel=channel,
            replicates=reps, instrument_mean=avg, instrument_sd=sd,
            instrument_rsd=rsd, instrument_error=error,
            exported_replicate_count=count,
            source=os.path.basename(path),
        ))
    keys = [(r.sequence, r.channel) for r in result]
    if len(keys) != len(set(keys)):
        raise ValueError('CSV contains multiple rows for the same sequence/channel. Use one row per channel.')
    return sorted(result, key=lambda r: (r.sequence, r.channel))


def auto_assign(readings: Sequence[Reading]) -> Dict[int, Assignment]:
    """Compatibility wrapper around the single identification service.

    An earlier development build had a second, divergent classifier here. The roles come
    from plasmati_automation.identify() for the GUI, CLI and this function.
    """
    project = Project(list(readings), _initial_assignments(readings), lines_for_run(readings))
    identification.identify(project)
    return project.assignments


def _initial_assignments(readings: Sequence[Reading]) -> Dict[int, Assignment]:
    first: Dict[int, Reading] = {}
    for reading in readings:
        first.setdefault(reading.sequence, reading)
    return {seq: Assignment(sequence=seq, position=r.position, sample_id=r.sample_id.strip(),
                            report_name='')
            for seq, r in sorted(first.items())}


def lines_for_run(readings: Sequence[Reading]) -> Dict[str, ChannelSetting]:
    """A default ChannelSetting for every wavelength measured in `readings`, keyed by wavelength name."""
    return {channel: ChannelSetting(channel) for channel in sorted({r.channel for r in readings})}


MIN_KEPT_REPLICATES = 3


def excluded_replicates(assignment, channel) -> List[int]:
    """The replicate numbers (from 1) that the analyst excluded for this measurement and wavelength."""
    entry = (getattr(assignment, 'replicate_exclusions', None) or {}).get(channel) or {}
    return sorted({int(i) for i in entry.get('replicates', [])})


def replicates_by_hand(assignment, channel):
    """The user's own choice of replicates for this measurement and wavelength ({'replicates', 'reason'}, where
    'replicates' are the numbers that are not used and can be empty), or None when the outlier test decides."""
    return (getattr(assignment, 'replicate_exclusions', None) or {}).get(channel)


def exclude_replicates(project, sequence, channel, replicates, reason, time=None):
    """Exclude replicates of one sample measurement at one wavelength by hand (numbers from 1), with a reason.
    An empty list with a reason uses all replicates, also one that the test would remove. An empty list without a reason
    gives the choice back to the outlier test. The decision is written to the decision log. At least three replicates
    must remain."""
    assn = project.assignments[sequence]
    if assn.role != 'Sample':
        raise ValueError('Only the replicates of samples can be chosen by hand.')
    reading = _reading_lookup(project.readings).get((sequence, channel))
    if reading is None or not reading.replicates:
        raise ValueError('The file contains no replicates for this measurement at this wavelength.')
    numbers = sorted({int(i) for i in replicates})
    n = len(reading.replicates)
    if any(i < 1 or i > n for i in numbers):
        raise ValueError(f'Replicate numbers must be between 1 and {n}.')
    if n - len(numbers) < MIN_KEPT_REPLICATES:
        raise ValueError(f'At least {MIN_KEPT_REPLICATES} replicates must stay.')
    reason = (reason or '').strip()
    if numbers and not reason:
        raise ValueError('Write the reason.')
    if reason:
        assn.replicate_exclusions[channel] = {'replicates': numbers, 'reason': reason}
    else:
        assn.replicate_exclusions.pop(channel, None)
    project.decision_log.append({'action': 'replicate_exclusion', 'time': time or utc_now(), 'sequence': sequence,
                                 'channel': channel, 'replicates': numbers,
                                 'reason': reason or 'Back to automatic'})


def filter_replicates(reading: Reading, rsd_limit: Optional[float] = None, enabled: bool = True,
                      use_instrument_statistics: bool = True, rule: str = 'grubbs', excluded: Sequence[int] = ()
                      ) -> Tuple[List[float], List[int], List[int], float, float]:
    """The outlier test of `rule` on the most extreme replicate (Dixon's Q test or Grubbs' test, both at 95 %), with
    4 or more replicates; at least 3 are always kept. Replicates that the analyst excluded (numbers from 1 in
    `excluded`) are removed instead, and then no test is made: the analyst's decision replaces the test for this
    result. rsd_limit is not used.
    The original export remains intact.
    """
    if reading.instrument_error:
        raise ValueError(reading.instrument_error)
    values = list(reading.replicates)
    if not values:
        avg = reading.raw_mean
        initial = reading.instrument_rsd
        if initial is None:
            initial = 100 * reading.raw_sd / abs(avg) if reading.raw_sd is not None and avg else math.inf
        return [avg], [], [], initial, initial
    if len(values) < 3:
        raise ValueError('Fewer than three exported replicates: confirm completeness; no partial automatic acceptance.')
    if any(not math.isfinite(v) for v in values):
        raise ValueError('Invalid replicate concentration; partial acceptance is not automatic.')
    if reading.exported_replicate_count and len(values) != reading.exported_replicate_count:
        raise ValueError('Missing replicate attempts: complete the record before filtering.')
    initial = reading.instrument_rsd if use_instrument_statistics else None
    if initial is None:
        initial = percent_rsd(values)
    keep = list(range(len(values)))
    current = initial
    excluded = sorted({int(i) for i in excluded})
    if excluded:
        if any(i < 1 or i > len(values) for i in excluded):
            raise ValueError('An excluded replicate number is outside the exported replicates.')
        if len(values) - len(excluded) < MIN_KEPT_REPLICATES:
            raise ValueError(f'At least {MIN_KEPT_REPLICATES} replicates must remain after the exclusion by hand.')
        keep = [i for i in keep if i + 1 not in excluded]
        current = percent_rsd([values[i] for i in keep])
    elif enabled and len(values) >= 4:
        # At least 3 replicates are always kept: with 3, no removal.
        idx, _, _, _ = grubbs_test(values) if rule == 'grubbs' else dixon_test(values)
        if idx is not None:
            keep.remove(idx)
            current = percent_rsd([values[i] for i in keep])
    removed = [i + 1 for i in range(len(values)) if i not in keep]
    return [values[i] for i in keep], [i + 1 for i in keep], removed, initial, current


def interpolate(seq: int, a_seq: int, a_value: float, b_seq: int, b_value: float) -> float:
    """Linear interpolation by measurement position between two standard readings.

    Returns the value at sequence `seq` on the line through (a_seq, a_value) and (b_seq, b_value). The same
    reading on both sides (standards on one side only) returns that reading."""
    if b_seq == a_seq and a_value == b_value:
        return a_value          # the same reading on both sides (standards on one side only)
    if b_seq <= a_seq:
        raise ValueError('Correction endpoints must be strictly increasing.')
    if not a_seq <= seq <= b_seq:
        raise ValueError(f'Sequence {seq} is outside brackets {a_seq}-{b_seq}.')
    if not all(math.isfinite(v) for v in (a_value, b_value)):
        raise ValueError('Nonfinite correction endpoint.')
    return a_value + (b_value - a_value) * (seq - a_seq) / (b_seq - a_seq)


def reporting_decimals(value: float) -> int:
    """Number of decimals for a value: 3 below 10, 2 below 100, 1 below 1000, otherwise 0. A value that would be shown as
    zero gets two significant digits."""
    mag = abs(float(value))
    if 1e-9 < mag < 0.0005:                  # would be shown as 0.000: two significant digits instead (0.0002 -> 0.00020)
        return 1 - math.floor(math.log10(mag))
    return 3 if mag < 10 else 2 if mag < 100 else 1 if mag < 1000 else 0


def display_decimals(value: float, uf: float = 1.0) -> int:
    """Decimals for the reported mean, rechecked after rounding (9.9996 -> 10.00).

    The rule (3 decimals below 10, 2 below 100, 1 below 1000, else 0) is applied in mg/L or mg/kg.
    In another unit (uf = factor from mg/L or mg/kg) the decimals move with the unit, so the same
    digits are shown: 0.123 mg/L = 0.000123 g/L = 123 µg/L."""
    base = value / uf
    dp = reporting_decimals(base)
    if abs(base) >= 0.0005:
        dp = min(dp, reporting_decimals(round(base, dp)))
    return max(0, dp + round(math.log10(1 / uf)))


def fixed_text(value: float, decimals: int) -> str:
    """The value with this many decimals, rounded half-up on the shortest decimal form of the number (1.0625 -> '1.063',
    0.0125 -> '0.013'). The one rounding rule of every result, SD and limit on the screen and in the files (G2)."""
    from decimal import Decimal, ROUND_HALF_UP
    q = Decimal(repr(float(value))).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
    return f'{q:.{decimals}f}'


def format_sample_limit(limit: float, uf: float = 1.0) -> str:
    """A limit calculated for one sample (mg/kg of a solid), rounded half-up with the result rule:
    0.299820108 -> '0.300', 24.6986762 -> '24.70'."""
    return fixed_text(limit, display_decimals(limit, uf))


def format_report(value: float, extra: int = 0, uf: float = 1.0) -> str:
    """A result as text with the reporting decimals (see display_decimals), plus `extra` decimals."""
    return fixed_text(value, display_decimals(value, uf) + extra)


def format_dl(dl: float) -> str:
    """A limit as text, with up to 9 significant digits."""
    return f'{dl:.9g}'


def _reading_lookup(readings: Sequence[Reading]) -> Dict[Tuple[int, str], Reading]:
    out = {}
    for r in readings:
        key = r.sequence, r.channel
        if key in out:
            raise ValueError(f'Duplicate measurement identity {key}. Do not merge separate runs.')
        out[key] = r
    return out


def _bracket_samples(assignments: Dict[int, Assignment], seq: int, roles: Tuple[str, ...],
                     one_side: bool = False) -> Tuple[int, int]:
    """The blanks before and after a measurement. one_side=True: when the run has blanks on one side only (for
    example one blank at the start), that blank is used for both (no drift of the blank can be corrected)."""
    seqs = sorted(a.sequence for a in assignments.values() if a.role in roles)
    pre = [s for s in seqs if s < seq]
    post = [s for s in seqs if s > seq]
    if one_side and (pre or post) and not (pre and post):
        b = pre[-1] if pre else post[0]
        return b, b
    if not pre or not post:
        raise ValueError('Missing bracketing sample blank(s). Check Run roles.')
    return pre[-1], post[0]


def _scope_elements(assignment: Assignment) -> List[str]:
    return [x for x in re.split(r'[,+;\s]+', assignment.standard_element) if x]


def standard_contents(assignment: Assignment) -> str:
    """What a standard contains, with the real concentrations: "Ca 100, Mg 25" (empty for other solutions)."""
    if assignment.role != 'Standard' or assignment.standard_level is None:
        return ''
    if assignment.standard_element == '*':
        return f'All elements {float(assignment.standard_level):g}'
    return ', '.join(f'{el} {float(assignment.standard_level) * assignment.standard_multipliers.get(el, 1.0):g}'
                     for el in _scope_elements(assignment) if el != '?')


def _scope_contains(assignment: Assignment, element: str) -> bool:
    return assignment.standard_element == '*' or element in _scope_elements(assignment)


def _standards_plain(project: Project, element: str, channel: str, sample_min: int, sample_max: int,
                     book: Dict[Tuple[int, str], Reading], blank_override: Optional[Dict[str, int]] = None
                     ) -> Dict[float, Tuple[Tuple[int, float], Tuple[int, float]]]:
    """Use element-specific preparations first, otherwise a documented group.
    The standard blank is the one measured before the standard on the same side of the samples, or the last blank
    before it when that side has none (a run with one blank). A level is used with its readings before and after the
    samples. A level that was measured on one side only, by the design of the run, is used with that reading for both
    sides (no drift can be corrected; the analyst is asked first).
    All levels are read from actual preparations; stock concentration is not
    substituted for the nominal concentration of a measured vial.
    """
    standards = [a for a in project.assignments.values() if a.role == 'Standard' and
                 a.standard_level is not None and _scope_contains(a, element)]
    by_level = defaultdict(list)
    for a in standards:
        lvl = float(a.standard_level) * a.standard_multipliers.get(element, 1.0)
        if lvl <= 0 or not math.isfinite(lvl):
            continue
        by_level[lvl].append(a)
    blanks_all = [b for b in project.assignments.values() if b.role in ('Standard blank', 'Both blanks')]
    if not blanks_all:
        blanks_all = [b for b in project.assignments.values() if b.role == 'Sample blank']
    uncorrected = project.settings.correction_model == 'instrument'
    output, one_sided = {}, {}
    for lvl, candidates in sorted(by_level.items()):
        corrected = []
        for side in ('before', 'after'):
            cs = [a for a in candidates if (a.sequence < sample_min if side == 'before' else a.sequence > sample_max)]
            cs.sort(key=lambda a: (a.standard_element != element,
                                   len(_scope_elements(a)) if a.standard_element != '*' else 999,
                                   abs(a.sequence - (sample_min if side == 'before' else sample_max))))
            val = None
            for a in cs:
                if uncorrected:                 # the instrument's reading itself, no blank subtracted
                    rr = book.get((a.sequence, channel))
                    if _has_value(rr) and math.isfinite(rr.raw_mean):     # also zero or below: a wrong standard
                        val = (a.sequence, rr.raw_mean)
                        break
                    continue
                if blank_override and side in blank_override:
                    b = project.assignments[blank_override[side]]
                else:
                    blanks = [b for b in blanks_all if b.sequence < a.sequence
                              and (b.sequence < sample_min if side == 'before' else b.sequence > sample_max)]
                    if not blanks:             # a run with one blank: it serves these standards too
                        blanks = [b for b in blanks_all if b.sequence < a.sequence]
                    if not blanks:
                        continue
                    b = max(blanks, key=lambda x: x.sequence)
                rr = book.get((a.sequence, channel))
                br = book.get((b.sequence, channel))
                if rr is None or br is None:
                    continue
                try:
                    value = rr.raw_mean - br.raw_mean
                    if not math.isfinite(value) or value <= 0:
                        continue
                except ValueError:
                    continue
                val = (a.sequence, value)
                break
            if val is not None:
                corrected.append(val)
        if len(corrected) == 2:
            output[lvl] = (corrected[0], corrected[1])
        elif len(corrected) == 1 and not (any(a.sequence < sample_min for a in candidates)
                                          and any(a.sequence > sample_max for a in candidates)):
            # measured on one side of these samples only (for example samples after the last standard)
            one_sided[lvl] = (corrected[0], corrected[0])
    output.update(one_sided)
    return dict(sorted(output.items()))


def _has_value(r) -> bool:
    return r is not None and not r.instrument_error and (bool(r.replicates) or r.instrument_mean is not None)


def _blank_check(project: Project, element: str, channel: str, sample_min: int, sample_max: int,
                 book: Dict[Tuple[int, str], Reading], side: str) -> Optional[Dict[str, Any]]:
    """Whether the standards on one side of the samples should be corrected with the standard blank of the
    other side.

    Used only when, on this side, a standard reads no more than its own standard blank. The raw readings of
    the lowest and highest standard on this side give a straight line; where it meets zero concentration is
    the blank that is really under these standards. The other side's standard blank is used when that point
    agrees with it (within 10 % of the low standard) and not with this side's own blank. Returns None when the
    rule does not apply, else a dict with ok=True/False and the numbers."""
    other = 'after' if side == 'before' else 'before'
    on_side = (lambda q: q < sample_min) if side == 'before' else (lambda q: q > sample_max)
    on_other = (lambda q: q < sample_min) if other == 'before' else (lambda q: q > sample_max)
    std_blanks = [b for b in project.assignments.values() if b.role in ('Standard blank', 'Both blanks')]
    readings = {}
    for lvl in _planned_levels(project, element):
        cands = [a for a in project.assignments.values() if a.role == 'Standard' and a.standard_level is not None
                 and _scope_contains(a, element) and on_side(a.sequence)
                 and abs(float(a.standard_level) * a.standard_multipliers.get(element, 1.0) - lvl) < 1e-12]
        cands.sort(key=lambda a: abs(a.sequence - (sample_min if side == 'before' else sample_max)))
        for a in cands:
            r = book.get((a.sequence, channel))
            if _has_value(r):
                readings[lvl] = (a, r.raw_mean)
                break
    if len(readings) < 2:
        return None
    lo, hi = min(readings), max(readings)

    def blank_before(seq, side_test):
        bs = [b for b in std_blanks if b.sequence < seq and side_test(b.sequence)]
        return max(bs, key=lambda b: b.sequence) if bs else None
    own = blank_before(readings[lo][0].sequence, on_side)
    if own is None or not _has_value(book.get((own.sequence, channel))):
        return None
    own_v = book[(own.sequence, channel)].raw_mean
    if all(raw - own_v > 0 for _, raw in readings.values()):
        return None                          # this side's own blank works: nothing to do
    other_stds = [a for a in project.assignments.values() if a.role == 'Standard' and a.standard_level is not None
                  and _scope_contains(a, element) and on_other(a.sequence)]
    if not other_stds:
        return None
    first_other = min(other_stds, key=lambda a: a.sequence)
    alt = blank_before(first_other.sequence, on_other)       # the standard blank in front of the other side's standards
    if alt is None or not _has_value(book.get((alt.sequence, channel))):
        return None
    alt_v = book[(alt.sequence, channel)].raw_mean
    r_lo, r_hi = readings[lo][1], readings[hi][1]
    zero = r_lo - (r_hi - r_lo) / (hi - lo) * lo
    tol = STANDARD_CHECK_TOLERANCE * lo
    ok = (abs(zero - alt_v) <= tol and abs(zero - own_v) > tol
          and all(raw - alt_v > 0 for _, raw in readings.values()))
    return {'ok': ok, 'side': side, 'other': other, 'own_seq': own.sequence, 'own_pos': own.position,
            'own_name': own.sample_id, 'own': own_v, 'used_seq': alt.sequence, 'used_pos': alt.position,
            'used_name': alt.sample_id, 'used': alt_v, 'zero': zero, 'low': lo, 'high': hi}


def blank_check_text(fix: Dict[str, Any], element: str) -> str:
    """The remark for a result whose standards were corrected with the other side's standard blank."""
    return (f'The standard blank {fix["side"]} the samples ("{fix["own_name"]}", autosampler position {fix["own_pos"]}, '
            f'measurement {fix["own_seq"]}) reads {fix["own"]:.4g} mg/L {element}, as much as or more than a standard, so '
            f'the standards {fix["side"]} the samples were corrected with the standard blank {fix["other"]} the samples '
            f'("{fix["used_name"]}", autosampler position {fix["used_pos"]}, measurement {fix["used_seq"]}, '
            f'{fix["used"]:.4g} mg/L). The standards {fix["side"]} the samples agree with it: the line '
            f'through the {fix["low"]:g} and {fix["high"]:g} mg/L standards gives {fix["zero"]:.3g} mg/L at zero '
            'concentration.')


def _standards_for_element(project: Project, element: str, channel: str, sample_min: int, sample_max: int,
                           book: Dict[Tuple[int, str], Reading], info: Optional[Dict[str, Any]] = None
                           ) -> Dict[float, Tuple[Tuple[int, float], Tuple[int, float]]]:
    """Use element-specific preparations first, otherwise a documented group.
    Standards require a standard blank in the SAME before/after region; only when that blank reads as much as a
    standard and the standards themselves show that the other side's blank fits them, that one is used
    (_blank_check; the result is then marked OTHER_BLANK)."""
    out = _standards_plain(project, element, channel, sample_min, sample_max, book)
    if len(out) >= 2 or len(_planned_levels(project, element)) < 2 or project.settings.correction_model == 'instrument':
        return out
    for side in ('after', 'before'):
        fix = _blank_check(project, element, channel, sample_min, sample_max, book, side)
        if fix and fix['ok']:
            fixed = _standards_plain(project, element, channel, sample_min, sample_max, book,
                                     blank_override={side: fix['used_seq']})
            if len(fixed) >= 2:
                if info is not None:
                    info.update(fix)
                return fixed
    return out


def standard_pair_problems(project: Project, element: str, channel: str, sample_min: int, sample_max: int,
                           book: Dict[Tuple[int, str], Reading]) -> List[str]:
    """Why a standard level of this element has no usable reading before or after the samples, in plain words
    (the same checks as _standards_for_element, which takes the first usable standard on each side)."""
    unit = 'mg/L'
    out = []
    usable = _standards_for_element(project, element, channel, sample_min, sample_max, book)
    blanks_all = ([b for b in project.assignments.values() if b.role in ('Standard blank', 'Both blanks')]
                  or [b for b in project.assignments.values() if b.role == 'Sample blank'])
    for lvl in _planned_levels(project, element):
        if lvl in usable:
            continue
        cands = [a for a in project.assignments.values() if a.role == 'Standard' and a.standard_level is not None
                 and _scope_contains(a, element)
                 and abs(float(a.standard_level) * a.standard_multipliers.get(element, 1.0) - lvl) < 1e-12]
        for side, label in (('before', 'before'), ('after', 'after')):
            cs = [a for a in cands if (a.sequence < sample_min if side == 'before' else a.sequence > sample_max)]
            if not cs:
                out.append(f'no {lvl:g} {unit} standard was measured {label} the samples')
                continue
            a = min(cs, key=lambda x: abs(x.sequence - (sample_min if side == 'before' else sample_max)))
            blanks = [b for b in blanks_all if b.sequence < a.sequence
                      and (b.sequence < sample_min if side == 'before' else b.sequence > sample_max)]
            blanks = blanks or [b for b in blanks_all if b.sequence < a.sequence]      # as in _standards_plain
            if not blanks:
                out.append(f'the {lvl:g} {unit} standard {label} the samples has no standard blank measured before it')
                continue
            b = max(blanks, key=lambda x: x.sequence)
            rr, br = book.get((a.sequence, channel)), book.get((b.sequence, channel))
            if rr is None or rr.instrument_error or (not rr.replicates and rr.instrument_mean is None):
                why = f' ({rr.instrument_error.rstrip(".")})' if rr is not None and rr.instrument_error else ''
                out.append(f'the {lvl:g} {unit} standard {label} the samples has no value{why}')
                continue
            if br is None or br.instrument_error or (not br.replicates and br.instrument_mean is None):
                out.append(f'its standard blank {label} the samples ({b.sample_id}) has no value')
                continue
            try:
                s_val, b_val = rr.raw_mean, br.raw_mean
            except ValueError:
                continue
            if s_val - b_val <= 0:
                fix = None if s_val < 0.1 * lvl else _blank_check(project, element, channel, sample_min, sample_max,
                                                                 book, side)
                if fix and not fix['ok']:
                    out.append(f'the {lvl:g} {unit} standard {label} the samples reads {s_val:.4g} {unit}, but its standard '
                               f'blank "{b.sample_id}" reads {b_val:.4g} {unit}; the standard blank {fix["other"]} the samples '
                               f'({fix["used"]:.4g} {unit}) was not used instead, because the standards {label} the samples do '
                               f'not agree with it (the line through them gives {fix["zero"]:.3g} {unit} at zero concentration)')
                    continue
                if s_val < 0.1 * lvl:
                    # the standard itself shows (almost) nothing: not a blank problem
                    out.append(f'the {lvl:g} {unit} standard {label} the samples reads only {s_val:.4g} {unit}; check that '
                               f'this standard contains {element} and that this wavelength works')
                else:
                    note = ('; this can be carry-over from the samples into the acid'
                            if side == 'after' and b_val > 0.1 * lvl else '')
                    out.append(f'the {lvl:g} {unit} standard {label} the samples reads {s_val:.4g} {unit}, but its standard '
                               f'blank "{b.sample_id}" reads {b_val:.4g} {unit}, as much or more{note}')
    return out


def _planned_levels(project: Project, element: str) -> List[float]:
    """The standard levels labeled for this element (whether or not their readings are usable)."""
    levels = set()
    for a in project.assignments.values():
        if a.role == 'Standard' and a.standard_level is not None and _scope_contains(a, element):
            lvl = float(a.standard_level) * a.standard_multipliers.get(element, 1.0)
            if lvl > 0 and math.isfinite(lvl):
                levels.add(lvl)
    return sorted(levels)


def _low_only_level(ctx, element: str) -> Optional[float]:
    planned = _planned_levels(ctx.project, element)
    if len(planned) == 1:
        # The run has one standard level for this element (a single standard, as in many runs of other
        # laboratories): the line goes through the blank and this standard, by the run's design.
        channels = [c for c, cfg in ctx.project.channels.items() if cfg.enabled and split_channel(c)[0] == element]
        return planned[0] if any(sorted(ctx.standards(element, c)) == planned for c in channels) else None
    if len(planned) < 2:
        return None
    low = planned[0]
    channels = [c for c, cfg in ctx.project.channels.items() if cfg.enabled and split_channel(c)[0] == element]
    usable = [sorted(ctx.standards(element, c)) for c in channels]
    if any(levels and levels != [low] for levels in usable):
        return None          # a higher standard is usable on some wavelength: the normal calculation applies
    if not any(levels == [low] for levels in usable):
        return None
    # The higher standards must be unusable because the instrument gave no value (for example saturated),
    # not because they read a value that does not fit: that points to a problem to be looked at.
    highs = [a.sequence for a in ctx.project.assignments.values() if a.role == 'Standard' and a.standard_level is not None
             and _scope_contains(a, element)
             and float(a.standard_level) * a.standard_multipliers.get(element, 1.0) > low]
    for c in channels:
        readings = [ctx.book.get((s, c)) for s in highs]
        if not any(r is None or r.instrument_error for r in readings):
            return None
    return low


ONE_STANDARD_NOTE = ('Only the {low:g} mg/L standard was usable (the instrument gave no value for the higher '
                     'standard on any wavelength, for example saturated): {what}')


SOLID_UNITS = {'mg/kg': 1.0, 'mg/100 g': 0.1, 'g/kg': 0.001, '% (w/w)': 0.0001, 'µg/kg': 1000.0}
LIQUID_UNITS = {'mg/L': 1.0, 'µg/L': 1000.0, 'g/L': 0.001}
CORRECTION_MODELS = {'two_point': 'Calibration line through the blank, the low and the high standard',
                     'single_standard': 'One standard, chosen by the size of the reading',
                     'instrument': 'Instrument results with quality check (no correction with blanks or standards)'}
REPLICATE_RULES = {'grubbs': "Grubbs' test (95 %), only at or above the limit",
                   'dixon': "Dixon's Q test (95 %), only at or above the limit"}
REPLICATE_TEST_NAMES = {'dixon': "Dixon's Q test", 'grubbs': "Grubbs' test"}


def replicate_test_name(rule):
    """The name of the outlier test of a replicate rule, for notes and reports."""
    return REPLICATE_TEST_NAMES.get(rule, "the outlier test")
CHANNEL_SCORES = {'calibration': 'Calibration standards: smallest average error in % when read back on the calibration line',
                  'percent': 'Check standards: smallest average error in % before and after the samples',
                  'mg_l': 'Check standards: smallest average error in mg/L before and after the samples'}
MASTER_NAME = 'Built-in limit table'                # example values: used only for the demos
NO_LIMIT_TABLE = 'No limit table'                   # a real run of a user who has not given limits
OWN_TABLE_NAME = 'Own limit table'                  # the limit table of the user


def method_name(settings):
    """The name of the instrument method of the run, or '' when none is known."""
    return '' if settings.method in (MASTER_NAME, NO_LIMIT_TABLE, OWN_TABLE_NAME) else settings.method


def limit_table_words(project):
    """Where the preference order of the wavelengths and the reporting limits come from, for the reports."""
    source = (project.method_recognition or {}).get('source') or ''
    if project.settings.method_source != 'master':
        return "The run's own method table"
    if source == NO_LIMIT_TABLE or project.settings.method == NO_LIMIT_TABLE:
        return 'No limit table was given, so the results have no reporting limit'
    if source == MASTER_NAME:
        return 'Built-in limit table (example values, for the demos only)'
    return source or 'Limit table of the user'


def run_name(settings):
    """The name of the run for folders and titles: the project name, else the method name, else 'Plasmatti run'."""
    return settings.project or method_name(settings) or 'Plasmatti run'
# Dixon's Q, 95 % confidence, two-sided (Rorabacher, Anal. Chem. 63 (1991) 139-146)
DIXON_Q95 = {3: 0.970, 4: 0.829, 5: 0.710, 6: 0.625, 7: 0.568, 8: 0.526, 9: 0.493, 10: 0.466}


def screen_category(r):
    """Category used on screen. A below-limit result whose only other flag is a high RSD
    counts as 'below limit' here (scatter near zero is expected); the flag itself stays
    in the details and in the export."""
    if r.category == 'attention' and any(f.startswith('BELOW_') for f in r.flags) and \
            all(f.startswith('BELOW_') or f == 'HIGH_RSD' for f in r.flags):
        return 'below_limit'
    return r.category


SCREEN_LABELS = {'ok': 'Measured', 'below_limit': 'Below limit', 'attention': 'Needs attention',
                 'blocked': 'Not calculated'}
CATEGORY_COLORS = {'ok': ('#FFFFFF', '#0F172A'), 'below_limit': ('#F1F5F9', '#64748B'),
                    'attention': ('#FFEBD2', '#7C2D12'), 'blocked': ('#FDE2E2', '#7F1D1D')}


SOLID_CALIBRATED = 'Solid calibrated'      # a solid whose concentrations come from a calibration with solid standards
SAMPLE_TYPE_NAMES = {'Liquid': 'Liquid', 'Solid': 'Solid',
                     SOLID_CALIBRATED: 'Solid, calibrated with solid standards'}


def unit_choices(sample_type):
    """The reporting units for a sample type, each with its factor from mg/L (liquids) or mg/kg (solids)."""
    return SOLID_UNITS if sample_type in ('Solid', SOLID_CALIBRATED) else LIQUID_UNITS


def report_unit(settings):
    """The unit in which results are reported: the chosen unit if it fits the sample type, else mg/L or mg/kg."""
    units = unit_choices(settings.sample_type)
    return settings.report_unit if settings.report_unit in units else next(iter(units))


def dixon_test(values):
    """One Dixon Q test on the most extreme replicate. Returns (index or None, Q, Q_crit, side)."""
    n = len(values)
    crit = DIXON_Q95.get(n)
    if crit is None:
        return None, None, None, ''
    order = sorted(range(n), key=lambda i: (values[i], i))
    low, high = values[order[0]], values[order[-1]]
    spread = high - low
    if not spread > 0:
        return None, 0.0, crit, ''
    q_low = (values[order[1]] - low) / spread
    q_high = (high - values[order[-2]]) / spread
    if q_high >= q_low:
        q, idx, side = q_high, order[-1], 'largest'
    else:
        q, idx, side = q_low, order[0], 'smallest'
    return (idx if q > crit else None), q, crit, side


def _betacf(a, b, x):
    """Continued fraction of the incomplete beta function (modified Lentz)."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return h


def _betai(a, b, x):
    """Regularized incomplete beta function I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def t_upper_quantile(p, df):
    """The value t with P(T > t) = p for Student's t with df degrees of freedom (0 < p < 0.5), by bisection."""
    tail = lambda t: 0.5 * _betai(df / 2.0, 0.5, df / (df + t * t))
    lo, hi = 0.0, 1.0
    while tail(hi) > p:
        hi *= 2.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if tail(mid) > p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def grubbs_critical(n, alpha=0.05):
    """Two-sided critical value of Grubbs' test (Grubbs, Technometrics 11 (1969) 1-21):
    G_crit = (n - 1) / sqrt(n) × sqrt(t² / (n - 2 + t²)), with t the upper alpha / (2n) point of Student's t with
    n - 2 degrees of freedom."""
    if n < 3:
        return None
    t = t_upper_quantile(alpha / (2.0 * n), n - 2)
    return (n - 1) / math.sqrt(n) * math.sqrt(t * t / (n - 2 + t * t))


def grubbs_test(values):
    """One two-sided Grubbs test (95 %) on the replicate farthest from the mean: G = |x - mean| / s, with s the
    sample standard deviation. Returns (index or None, G, G_crit, side)."""
    n = len(values)
    crit = grubbs_critical(n) if n <= 30 else None     # used with 3 to 30 replicates
    if crit is None:
        return None, None, None, ''
    m = sum(values) / n
    s = math.sqrt(sum((v - m) ** 2 for v in values) / (n - 1))
    if not s > 0:
        return None, 0.0, crit, ''
    order = sorted(range(n), key=lambda i: (values[i], i))
    g_low, g_high = (m - values[order[0]]) / s, (values[order[-1]] - m) / s
    if g_high >= g_low:
        g, idx, side = g_high, order[-1], 'largest'
    else:
        g, idx, side = g_low, order[0], 'smallest'
    return (idx if g > crit else None), g, crit, side


STANDARD_CHECK_TOLERANCE = 0.10      # a standard reading more than 10 % off its nominal value is reported
# The RSD of a result after the blank is subtracted (V7): a quantified result above this needs attention. At the
# limit of quantification, LOQ = 10 s (Eurachem 2025, section 5.3; ICH Q2(R2) 3.2.3), the RSD is about 10 %.
CORRECTED_RSD_LIMIT = 10.0
MARK_SYMBOLS = {'RECOMMENDED': '\u2605', 'ABOVE_RANGE': '\u2191', 'STANDARD_OFF': '\u2020', 'BLANK_OFF': '\u2021',
                'BLANKS_DIFFER': '\u2021'}


def mark_symbols(r) -> str:
    """The information marks after a value, for example ' ★' or ' ↑†'; '' when the result has none."""
    marks = list(getattr(r, 'marks', None) or [])
    if 'ABOVE_RANGE' not in marks and any(n.startswith('Above the highest standard') for n in r.notes):
        marks.append('ABOVE_RANGE')      # results calculated before the marks existed
    text = ''.join(MARK_SYMBOLS[m] for m in MARK_SYMBOLS if m in marks)
    return (' ' + text) if text else ''


def channel_score_words(project, analysis) -> str:
    """The rule that chose the wavelengths, in words; says so when the file had no calibration standards."""
    rule = project.settings.channel_score
    if rule == 'calibration' and 'calibration' not in analysis.channel_basis.values():
        return CHANNEL_SCORES['percent'] + ' (the file has no calibration standards)'
    return CHANNEL_SCORES.get(rule, rule)


def standard_off_words(correction_model) -> str:
    """What the mark † means, in words, for the correction that was used."""
    return (('a standard reads' if correction_model == 'instrument' else 'corrected with a standard')
            + f' more than {STANDARD_CHECK_TOLERANCE:.0%} from its nominal value')


BLANK_OFF_WORDS = 'the sample blank is not close to zero'


def _standards_off(d, standards, tolerance=None):
    """Notes for the standards actually used for this result that read more than the tolerance from their
    nominal value: below the low standard only the low one, above it both, with one standard that one."""
    tolerance = STANDARD_CHECK_TOLERANCE if tolerance is None else tolerance
    segment = d.get('segment')
    if segment in ('zero-low', 'one standard'):
        used = [d.get('low_level')]
    elif segment in ('low-high', 'both'):
        used = [d.get('low_level'), d.get('high_level')]
    else:
        used = [d.get('level')]
    out = []
    for level in used:
        if level is None or level not in standards:
            continue
        (s0, v0), (s1, v1) = standards[level]
        dev = [(v0 - level) / level, (v1 - level) / level]
        which = 'standard' if d.get('uncorrected') else 'standard used for this result'
        if max(abs(x) for x in dev) > tolerance + 1e-9 and s0 == s1:
            # standards on one side of the samples only: one reading
            out.append(f'The {level:g} mg/L {which} reads {v0:.4g} ({100 * dev[0]:+.0f} %): more '
                       f'than {tolerance:.0%} from its nominal value; the result may be biased.')
        elif max(abs(x) for x in dev) > tolerance + 1e-9:
            out.append(f'The {level:g} mg/L {which} reads {v0:.4g} before ({100 * dev[0]:+.0f} %) and '
                       f'{v1:.4g} after the samples ({100 * dev[1]:+.0f} %): more than {tolerance:.0%} from its nominal '
                       'value; the result may be biased.')
    return out


def standards_everywhere(ctx, element, channel):
    """The standards of one wavelength around every block of samples: [(level, (sequence, reading) before, (sequence,
    reading) after)]. In a run with one block these are the standards before and after all samples."""
    found = []
    for part in ctx.segment_contexts():
        for level, (before, after) in sorted(part.standards(element, channel).items()):
            if (level, before, after) not in found:
                found.append((level, before, after))
    return found


def standard_checks(ctx, selected, tolerance=STANDARD_CHECK_TOLERANCE):
    """Standards of the selected wavelengths whose blank-corrected reading is more than
    `tolerance` (fraction) away from the nominal value, before or after the samples.
    Information only: nothing in the calculation changes."""
    out, seen = [], set()
    for element, channel in sorted(selected.items()):
        for level, (s0, v0), (s1, v1) in standards_everywhere(ctx, element, channel):
            dev = [(v0 - level) / level, (v1 - level) / level]
            if max(abs(d) for d in dev) > tolerance + 1e-9 and (channel, level, s0, s1) not in seen:
                seen.add((channel, level, s0, s1))
                out.append({'element': element, 'channel': channel, 'level': level, 'unit': own_unit(ctx.project, 'mg/L'),
                            'before': v0, 'after': v1, 'before_pct': 100 * dev[0], 'after_pct': 100 * dev[1],
                            'sequences': [s0, s1]})
    return out


def standard_check_text(check):
    """One plain sentence for a standard check."""
    def pct(x):
        return f'{x:+.0f} %'
    lvl = f"{check['level']:g}"
    return (f"{check['element']} ({check['channel']}): the {lvl} {check.get('unit', 'mg/L')} standard reads {check['before']:.4g} before "
            f"({pct(check['before_pct'])}) and {check['after']:.4g} after the samples ({pct(check['after_pct'])}).")


class CorrectionContext:
    """Per-analysis cache: standard pairs are prepared once per channel.

    Built from the project at the start of one analyze() call; never reused
    after any project change (the GUI separately keys whole analyses on a
    digest of the inputs, decisions and settings).
    """

    def __init__(self, project: Project):
        self.project = project
        self.book = _reading_lookup(project.readings)
        samples = sorted(a.sequence for a in project.assignments.values() if a.role == 'Sample')
        if not samples:
            raise ValueError('No sample assignments.')
        self.first, self.last = samples[0], samples[-1]
        self._standards: Dict[Tuple[str, str], Dict] = {}
        self.blank_fixes: Dict[Tuple[str, str], Dict[str, Any]] = {}
        # Standards measured again between the samples (a long run bracketed several times) split the run into
        # segments: each sample is corrected with the standards nearest before and after it. With standards only
        # before and after all the samples there is one segment, and the context is the whole run.
        inner = sorted(a.sequence for a in project.assignments.values()
                       if a.role == 'Standard' and self.first < a.sequence < self.last)
        self.segments = {}
        self._children = {}
        if inner:
            for s in samples:
                before = max((q for q in inner if q < s), default=None)
                after = min((q for q in inner if q > s), default=None)
                self.segments[s] = (before, after)

    def for_sample(self, sequence):
        """The context of the segment of this sample (itself when the run has one segment)."""
        key = self.segments.get(sequence)
        if key is None:
            return self
        if key not in self._children:
            members = [q for q, k in self.segments.items() if k == key]
            child = object.__new__(CorrectionContext)
            child.project, child.book = self.project, self.book
            child.first, child.last = min(members), max(members)
            child._standards, child.blank_fixes = {}, {}
            child.segments, child._children = {}, {}
            self._children[key] = child
        return self._children[key]

    def segment_contexts(self):
        """The contexts of the segments in run order (the context itself for a run with one segment)."""
        if not self.segments:
            return [self]
        parts = {(c.first, c.last): c for c in (self.for_sample(q) for q in self.segments)}
        return [parts[k] for k in sorted(parts)]

    def segment_list(self):
        """[(first sample, last sample)] of the segments in run order (one entry for a run with one segment)."""
        if not self.segments:
            return [(self.first, self.last)]
        return sorted({(self.for_sample(q).first, self.for_sample(q).last) for q in self.segments})

    def standards(self, element: str, channel: str):
        """The standard readings of one wavelength: {level: ((sequence, reading) before, (sequence, reading) after)},
        with the standard blank subtracted. Prepared once per wavelength and kept."""
        key = (element, channel)
        if key not in self._standards:
            info = {}
            self._standards[key] = _standards_for_element(self.project, element, channel, self.first, self.last,
                                                          self.book, info)
            if info:
                self.blank_fixes[key] = info
        return self._standards[key]

    def low_only(self, element: str):
        """The low standard level when it is the only usable standard of this element: the session was
        prepared with a higher standard too, but no wavelength has a usable value for it (for example
        saturated). None otherwise."""
        if not hasattr(self, '_low_only'):
            self._low_only = {}
        if element not in self._low_only:
            self._low_only[element] = _low_only_level(self, element)
        return self._low_only[element]


READBACK_KEY = 'calibration_readback'
FAILED_KEY = 'calibration_failed'
NO_READBACK_NOTE = ('The file has no calibration standards, so the wavelengths were chosen with the standards measured '
                    'with the samples.')


def readback_points(project: Project) -> Dict[str, list]:
    """The calibration standards of each wavelength read back: {wavelength: [[concentration, read back]]}. For an element with
    a corrected calibration these are the standards that stay, on the new line; a wavelength of it that could not be
    corrected has none, so it is not chosen."""
    out = dict((project.extra_fields or {}).get(READBACK_KEY) or {})
    for element, record in calibration.corrections(project).items():
        out = {c: p for c, p in out.items() if split_channel(c)[0] != element}
        out.update(record['readback'])
    return out


def failed_calibrations(project: Project) -> set:
    """The wavelengths where the instrument could not calibrate (no rising line; it then reports 0 for every measurement).
    A wavelength that was worked out again from the spectra has its own line."""
    extra = project.extra_fields or {}
    return set(extra.get(FAILED_KEY) or ()) - set(extra.get(spectra.SPECTRAL_KEY) or {})


def calibration_scores(project: Project) -> Dict[str, Dict[str, Any]]:
    """The calibration standards of each wavelength read back on the instrument's own line: {wavelength: {'standards':
    [(concentration, read back)], 'score': average error in %}}. The blank is left out. The numbers were taken from the
    instrument database at import (spectra.calibration_readback). A wavelength worked out again with another
    integration window has its own line, so its instrument calibration is not used."""
    extra = project.extra_fields or {}
    changed = extra.get(spectra.SPECTRAL_KEY) or {}
    out = {}
    for channel, points in readback_points(project).items():
        if channel in changed or not points:
            continue
        pairs = [(float(level), float(back)) for level, back in points]
        out[channel] = {'standards': pairs, 'score': mean(100 * abs(back - level) / level for level, back in pairs)}
    return out


def _with_sample_values(project, channels) -> List[str]:
    """The wavelengths with a value for at least half of the samples (all of them when none has)."""
    samples = {a.sequence for a in project.assignments.values() if a.role == 'Sample'}
    counts = {c: 0 for c in channels}
    for r in project.readings:
        if r.channel in counts and r.sequence in samples and _has_value(r):
            counts[r.channel] += 1
    return [c for c in channels if 2 * counts[c] >= len(samples)] or list(channels)


def _workable_channels(project, ctx, channels, uncorrected):
    """For an element without standards: the wavelengths that can give results in this run (all of them when none can).
    In a run corrected with a drift solution the wavelength needs a clear drift reading, and always a value for at least
    half of the samples."""
    def has_drift_reading(channel):
        try:
            drift_correction(project, ctx.book, channel, ctx.first)
            return True
        except ValueError:
            return False
    ready = list(channels)
    if not uncorrected and any(a.role == 'Drift solution' for a in project.assignments.values()):
        ready = [c for c in ready if has_drift_reading(c)] or ready
    return _with_sample_values(project, ready)


def _choose_on_calibration(project, channels, usable, calibration):
    """The usable wavelength whose calibration standards are read back with the smallest average error (None when no
    usable wavelength has them). Only wavelengths with all the calibration standards of the element are compared, so
    a wavelength without its highest standard (for example saturated) does not win on the others. A wavelength
    without a value for more than half of the samples (saturated in them) is left out when another one has values, and
    of the wavelengths left, those with a limit come first."""
    ready = _with_sample_values(project, [c for c in usable if c in calibration])
    if not ready:
        return None
    most = max(len(calibration[c]['standards']) for c in ready)
    ready = [c for c in ready if len(calibration[c]['standards']) == most]

    def has_limit(c):
        cfg = project.channels[c]
        return (cfg.dl_mg_kg if project.settings.sample_type == SOLID_CALIBRATED else cfg.dl_mg_l) is not None
    return min([c for c in ready if has_limit(c)] or ready, key=lambda c: (calibration[c]['score'], c))


def choose_channels(project: Project, context: Optional[CorrectionContext] = None
                    ) -> Tuple[Dict[str, str], Dict[str, Optional[float]], List[str]]:
    """Choose the wavelength of each element from the standards of the run.

    With the rule 'calibration' it is the wavelength whose calibration standards are read back best on the instrument's
    own line (_choose_on_calibration); an element without calibration standards in the file uses the standards measured with the samples.
    With the standards measured with the samples, each wavelength gets a score (the average error of the standards, in % or in mg/L as
    the rules say), and the best preference-1 wavelength is used unless its score is worse than the best preference-2
    wavelength by more than the margin `settings.relative_preference_tolerance`. A wavelength chosen by the
    analyst is always used. Returns (chosen wavelength per element, check-standard score per wavelength, notes);
    how each element was chosen is kept in `context.channel_basis`."""
    ctx = context or CorrectionContext(project)
    uncorrected = project.settings.correction_model == 'instrument'
    calibration = calibration_scores(project) if project.settings.channel_score == 'calibration' else {}
    basis = ctx.channel_basis = {}
    first, last = ctx.first, ctx.last
    by_element = defaultdict(list)
    for channel, cfg in project.channels.items():
        if cfg.enabled:
            by_element[split_channel(channel)[0]].append(channel)
    selected = {}
    scores = {}
    warnings = []
    if project.settings.channel_score == 'calibration' and not calibration:
        warnings.append(NO_READBACK_NOTE)
    for element, channels in sorted(by_element.items()):
        basis[element] = 'check'
        for channel in channels:
            standards = ctx.standards(element, channel)
            levels = sorted(standards)
            if len(levels) < 2 and not (levels and ctx.low_only(element) == levels[0]):
                scores[channel] = None
            elif len(levels) >= 2 and not (mean(obs for _, obs in standards[levels[-1]])
                                           > mean(obs for _, obs in standards[levels[0]])):
                # the high standard does not read higher than the low one: no calibration on this wavelength (V5)
                scores[channel] = None
                warnings.append(f'{channel}: the high standard does not read higher than the low standard; '
                                'this wavelength is not used.')
            elif project.settings.channel_score == 'mg_l':
                scores[channel] = mean(abs(obs - lvl) for lvl in (levels[0], levels[-1]) for _, obs in standards[lvl])
            else:
                scores[channel] = mean(100 * abs(obs - lvl) / lvl for lvl in (levels[0], levels[-1]) for _, obs in standards[lvl])
        manual = [c for c in channels if project.channels[c].manual_select]
        if len(manual) > 1:
            raise ValueError(f'{element}: choose only one manual channel.')
        if manual:
            selected[element] = manual[0]
            basis[element] = 'analyst'
            warnings.append(f'{element}: explicit channel override {manual[0]}.')
            continue
        usable = [c for c in channels if scores[c] is not None]
        usable = _with_sample_values(project, usable) if usable else usable
        if calibration:
            # without correction a wavelength does not need the standards measured with the samples
            best = _choose_on_calibration(project, channels, channels if uncorrected else usable, calibration)
            if best is not None:
                selected[element], basis[element] = best, 'calibration'
                continue
            if usable:
                warnings.append(f'{element}: no usable wavelength has calibration standards in the file; the wavelength '
                                'was chosen with the standards measured with the samples.')
        if usable and ctx.low_only(element) is not None:
            if len(_planned_levels(project, element)) == 1:
                warnings.append(f'{element}: the run has one standard ({ctx.low_only(element):g} mg/L), so the wavelength is chosen '
                                'on that standard.')
            else:
                warnings.append(f'{element}: only the {ctx.low_only(element):g} mg/L standard is usable on every wavelength '
                                '(the higher standard has no usable value); wavelength chosen on that standard.')
        if not usable:
            selected[element] = min(_workable_channels(project, ctx, channels, uncorrected),
                                    key=lambda c: (project.channels[c].preference_order or 999, c))
            basis[element] = 'none'
            if uncorrected:
                warnings.append(f'{element}: no standards to compare the wavelengths; {selected[element]} is used '
                                '(preference order, or the first by name when there is none).')
            elif any(a.role == 'Drift solution' for a in project.assignments.values()):
                warnings.append(f'{element}: no standards in this run, so the wavelength cannot be chosen on them; '
                                f'{selected[element]} is used (of the wavelengths with a clear drift reading and values for '
                                'the samples, the first in the preference order, or by name when there is none). Choose '
                                'another one with the Method button if needed.')
            else:
                warnings.append(f'{element}: no complete valid standard pairs; retained as BLOCKED, not omitted.')
            continue
        preferred = [c for c in usable if project.channels[c].preference_order == 1]
        second = [c for c in usable if project.channels[c].preference_order == 2]
        # Apply the documented 10% rule to the best view within each wavelength rank.
        if preferred and second:
            one = min(preferred, key=lambda c: (scores[c], c))
            two = min(second, key=lambda c: (scores[c], c))
            chosen = one if scores[one] <= scores[two] * (1 + project.settings.relative_preference_tolerance) + 1e-12 else two
            selected[element] = chosen
        elif preferred:
            selected[element] = min(preferred, key=lambda c: (scores[c], c))
            warnings.append(f'{element}: no valid preference-2 comparator; used best valid preference 1.')
        else:
            selected[element] = min(usable, key=lambda c: (scores[c], c))
            warnings.append(f'{element}: no valid preference-1 channel; used lowest available standard score. Review preferences.')
    return selected, scores, warnings


def straddles_low_standard(signals, s_low):
    """True when blank-corrected replicate signals lie strictly on both sides of the low standard's
    reading: some below S_low and some above. A replicate exactly at S_low lies on both lines."""
    return len(signals) >= 2 and any(y < s_low for y in signals) and any(y > s_low for y in signals)


def _instrument_converted(reading) -> bool:
    """True when the instrument reports a sample concentration that differs from the calibration concentration:
    it has already applied a dilution or a weight to this measurement."""
    return (reading is not None and reading.calibration_mean is not None and reading.instrument_mean is not None
            and not math.isclose(reading.calibration_mean, reading.instrument_mean, rel_tol=.0001, abs_tol=.000001))


# Names of a drift solution: "DRIFT", "DRIFT-1", "Drift 2x", "DRIFT 3 old", "Drift solution". Another name that starts with
# the word (a sample from Drift Creek) is asked.
DRIFT_NAME_RE = re.compile(r'\s*drift(?:[\s_-]*(?:\d+\s*x?|old|new|solution|standard|std|check|control|correction|monitor|'
                           r'iapso|[a-d]\b))*\s*$', re.I)
DRIFT_WORD_RE = re.compile(r'\s*drift\b', re.I)
DRIFT_NOTE_START = 'Corrected with the drift solution'


def drift_correction(project, book, channel, sequence):
    """The drift solution (role 'Drift solution'), for runs without standards of an element: a solution of unknown,
    constant concentration measured again through the run (ODP Technical Note 29, Murray, Miller & Kryc 2000,
    pp. 9-10 and 17). Its reading at a measurement is interpolated linearly by position between the drift readings
    before and after it (the nearest one outside them), and the factor is the first drift reading divided by it.
    A drift reading that is not clearly measured (not above zero, or replicate RSD above CORRECTED_RSD_LIMIT) is
    not used; no published rule says how to use one. Returns (factor, description)."""
    usable, skipped = [], []
    for a in sorted(project.assignments.values(), key=lambda x: x.sequence):
        if a.role != 'Drift solution':
            continue
        r = book.get((a.sequence, channel))
        if r is None or r.instrument_error or not _has_value(r):
            continue
        value, sd = r.raw_mean, r.raw_sd
        rsd = 100 * sd / value if sd is not None and value else (abs(r.instrument_rsd) if r.instrument_rsd is not None else None)
        if not (value > 0) or (rsd is not None and rsd > CORRECTED_RSD_LIMIT):
            skipped.append(a.sequence)
            continue
        usable.append((a.sequence, value))
    if not usable:
        raise ValueError('The drift solution gives no clear reading on this wavelength (none above zero with a replicate '
                         f'RSD of at most {CORRECTED_RSD_LIMIT:g} %), so this result is not corrected.')
    ref_seq, ref = usable[0]
    before = [u for u in usable if u[0] <= sequence]
    after = [u for u in usable if u[0] >= sequence]
    if before and after and before[-1][0] != after[0][0]:
        (p0, d0), (p1, d1) = before[-1], after[0]
        here = interpolate(sequence, p0, d0, p1, d1)
        where = f'interpolated between measurements {p0} ({d0:.6g}) and {p1} ({d1:.6g}): {here:.6g}'
    else:
        p0, here = (before[-1] if before else after[0])
        where = f'measurement {p0}, the nearest drift reading: {here:.6g}'
    factor = ref / here
    text = (f'drift reading {where}; first drift reading (measurement {ref_seq}): {ref:.6g}; '
            f'factor {ref:.6g} / {here:.6g} = {factor:.6g}')
    if skipped:
        text += '; not used (not clearly measured): measurement ' + ', '.join(map(str, skipped))
    return factor, text


def _drift_corrected(reading, project, book, kept, ids, removed, initial, final, raw, sd, b0, b1, notes, basis):
    """A result corrected with the drift solution: the instrument's own calibration is kept, and the sample and
    its blank are each multiplied by the drift factor at their own position before the blank is subtracted
    (ODP Technical Note 29, Data Reduction 2a-c: drift correction before blank subtraction)."""
    ch = reading.channel
    f, text = drift_correction(project, book, ch, reading.sequence)
    f0, _ = drift_correction(project, book, ch, b0)
    blank0 = book[(b0, ch)].raw_mean * f0
    if b0 == b1:
        blank = blank0
    else:
        f1, _ = drift_correction(project, book, ch, b1)
        blank = interpolate(reading.sequence, b0, blank0, b1, book[(b1, ch)].raw_mean * f1)
    y = raw * f - blank
    notes.append(f'{DRIFT_NOTE_START}: this run has no standard of {reading.element}, so the instrument\'s own '
                 f'calibration is used and only its drift is corrected ({text}). The sample and its blank are each '
                 'multiplied by the factor at their own position, then the blank is subtracted.')
    return dict(corrected=[x * f - blank for x in kept] if reading.replicates else [], kept=ids, removed=removed,
                initial=initial, final=final, blank=blank, factor=1 / f, level=None, mean=y,
                sd=(sd * f if sd is not None else None), notes=notes, basis=basis, slope=None, intercept=None,
                low_candidate=None, high_candidate=None, threshold=None, drift_factor=f)


NO_CORRECTION_NOTE = 'No correction: the instrument\'s result is used as it is, and the blanks and standards are only checked.'
BLANK_OFF_START = 'The sample blank is not close to zero'


def _uncorrected(reading, project, book, context, kept, ids, removed, initial, final, raw, sd, notes, basis):
    """The instrument's result as it is. The sample blanks around the sample are read for the quality check only, and the
    standards are checked by _standards_off."""
    notes.append(NO_CORRECTION_NOTE)
    near = None
    try:
        b0, b1 = _bracket_samples(project.assignments, reading.sequence, ('Sample blank', 'Both blanks'), one_side=True)
        v0, v1 = (book[(b, reading.channel)].raw_mean for b in (b0, b1))
        near = v0 if b0 == b1 else interpolate(reading.sequence, b0, v0, b1, v1)
    except (KeyError, ValueError):
        notes.append('No sample blank with a value on this wavelength, so the blank could not be checked.')
    standards = _for_sample(context, reading.sequence).standards(reading.element, reading.channel) if context else {}
    levels = sorted(standards)
    low, high = (levels[0], levels[-1]) if levels else (None, None)
    segment = None
    if levels:
        s_low = interpolate(reading.sequence, *standards[low][0], *standards[low][1])
        segment = 'one standard' if low == high else 'zero-low' if raw <= s_low else 'low-high'
    else:
        notes.append(f'No standard of {reading.element} with a value before and after the samples, so this wavelength '
                     'could not be checked.')
    return dict(corrected=list(kept) if reading.replicates else [], kept=ids, removed=removed, initial=initial, final=final,
                blank=None, factor=None, level=None, mean=raw, sd=sd, notes=notes, basis=basis, slope=None, intercept=None,
                low_level=low, high_level=high, segment=segment, checked_blank=near, uncorrected=True,
                low_candidate=None, high_candidate=None, threshold=None)


def _for_sample(ctx, sequence):
    """The correction context of the segment that holds this sample (the run itself when it has one segment)."""
    pick = getattr(ctx, 'for_sample', None)
    return pick(sequence) if pick is not None else ctx


def _correct_sample(reading: Reading, project: Project, book: Dict[Tuple[int, str], Reading], first: int, last: int,
                    context: Optional[CorrectionContext] = None, allow_removal: bool = True):
    assn = project.assignments[reading.sequence]
    summary_basis = project.settings.statistics_basis == 'instrument_when_unfiltered'
    by_hand = replicates_by_hand(assn, reading.channel)
    manual = excluded_replicates(assn, reading.channel)
    if manual and not reading.replicates:
        raise ValueError('Replicates were excluded by hand, but this measurement has no exported replicates.')
    kept, ids, removed, initial, final = filter_replicates(reading, project.settings.rsd_limit,
                                                           project.settings.auto_filter and allow_removal and by_hand is None, summary_basis,
                                                           rule=project.settings.replicate_rule, excluded=manual)
    notes = list(reading.import_notes)
    if split_channel(reading.channel)[2].startswith('unknown'):
        element_, wavelength_, _ = split_channel(reading.channel)
        same = [c for c in project.channels if c != reading.channel and split_channel(c)[:2] == (element_, wavelength_)]
        if any(not split_channel(c)[2].startswith('unknown') for c in same):
            raise ValueError('Axial/radial view not exported: confirm channel identity first.')
        notes.append('The file does not give the view (axial or radial) of this wavelength; '
                     + ('it is measured more than once in this run, and the lines are told apart by their order in the file.'
                        if same else 'it is measured in one view only in this run, so there is nothing to confuse it with.'))
    if _instrument_converted(reading) and (project.source_comparison or {}).get('export_profile'):
        raise ValueError(f'The export has two different concentrations: {reading.calibration_mean:g} mg/L in the measured '
                         f'solution and {reading.instrument_mean:g} mg/L after the instrument\'s factors, and the factors '
                         'differ between the lines of this measurement, so this result is not calculated. Check the '
                         'sample settings in the instrument method and export the run again.')
    if _instrument_converted(reading):
        raise ValueError(f'The instrument file has two different concentrations: Conc (Calib) {reading.calibration_mean:g} '
                         f'and Conc (Sample) {reading.instrument_mean:g} mg/L. The instrument may already have applied a '
                         'dilution or a weight, so this result is not calculated (a dilution must not be applied twice). '
                         'Check the sample settings in the instrument method and export the run again.')
    if not reading.replicates:
        notes.append('Summary-only: replicate rejection unavailable; no replicate values were reconstructed.')
    if manual:
        reason = (assn.replicate_exclusions.get(reading.channel) or {}).get('reason', '')
        notes.append('Excluded by the analyst: replicate ' + ', '.join(map(str, removed)) + (f' ({reason})' if reason else '')
                     + f'; {replicate_test_name(project.settings.replicate_rule)} is not used for this result.')
    elif by_hand is not None:
        notes.append(f'All replicates used by the analyst ({by_hand.get("reason", "")}); '
                     f'{replicate_test_name(project.settings.replicate_rule)} is not used for this result.')
    elif removed:
        notes.append(f'{replicate_test_name(project.settings.replicate_rule)} (95 %) removed replicate '
                     + ', '.join(map(str, removed)) + '.')
    raw = reading.raw_mean if summary_basis and not removed else mean(kept)
    sd = reading.raw_sd if summary_basis and not removed else (stdev(kept) if len(kept) > 1 else reading.raw_sd)
    if summary_basis and not removed and reading.instrument_mean is not None and reading.replicates:
        notes.append('Unfiltered mean/SD preserve exported instrument statistics; rounded displayed replicates may not reproduce the last digits. The affine correction is applied to the statistics and to each exported replicate separately.')
    basis = 'instrument summary (unfiltered)' if summary_basis and not removed and reading.instrument_mean is not None else 'exported retained replicates'
    if project.settings.correction_model == 'instrument':
        return _uncorrected(reading, project, book, context, kept, ids, removed, initial, final, raw, sd, notes, basis)
    b0, b1 = _bracket_samples(project.assignments, reading.sequence, ('Sample blank', 'Both blanks'), one_side=True)
    if (b0, reading.channel) not in book or (b1, reading.channel) not in book:
        raise ValueError('Required sample blank/channel missing.')
    if b0 == b1:
        blank = book[(b0, reading.channel)].raw_mean
        notes.append(f'The run has a sample blank on one side of the samples only (measurement {b0}): its reading is '
                     'subtracted as it is, without interpolation.')
    else:
        blank = interpolate(reading.sequence, b0, book[(b0, reading.channel)].raw_mean, b1, book[(b1, reading.channel)].raw_mean)
    fix = {}
    if context is not None:
        context = context.for_sample(reading.sequence)
        first, last = context.first, context.last
        standards = context.standards(reading.element, reading.channel)
        fix = context.blank_fixes.get((reading.element, reading.channel), {})
    else:
        standards = _standards_for_element(project, reading.element, reading.channel, first, last, book, fix)
    # the blanks and standards must be on the same basis as the sample: none converted by the instrument (F9)
    used = {b0, b1} | {seq for pair in standards.values() for seq, _ in pair} | {
        a.sequence for a in project.assignments.values() if a.role in ('Standard blank', 'Both blanks')}
    one_sided = sorted({pair[0][0] for pair in standards.values() if pair[0][0] == pair[1][0]})
    if one_sided:
        notes.append('Standards were measured on one side of this sample only (measurement '
                     + ', '.join(map(str, one_sided)) + '): their readings are used as they are, so a drift between '
                     'them and the sample cannot be corrected.')
    converted = sorted(q for q in used if _instrument_converted(book.get((q, reading.channel))))
    if converted and (project.source_comparison or {}).get('export_profile'):
        raise ValueError('The instrument applied different factors to the lines of blank or standard measurement '
                         + ', '.join(map(str, converted)) + ', so the samples are not calculated with it. Check the '
                         'sample settings in the instrument method and export the run again.')
    if converted:
        raise ValueError('The instrument file has two different concentrations (Conc (Calib) and Conc (Sample)) for blank or '
                         'standard measurement ' + ', '.join(map(str, converted)) + ' on this wavelength. The instrument may '
                         'already have applied a dilution or a weight to it, so the samples are not calculated with it. '
                         'Check the sample settings in the instrument method and export the run again.')
    if fix:
        notes.append(blank_check_text(fix, reading.element))
    low_only = (context.low_only(reading.element) if context is not None
                else _low_only_level(CorrectionContext(project), reading.element))
    if len(standards) == 1 and low_only is not None and low_only in standards:
        # Only the low standard is usable (the higher one has no value, e.g. saturated). At or below it
        # this is exactly the usual calculation (line through zero and the low standard); above it the
        # same line is extended, and the result is marked.
        low = low_only
        s_low = interpolate(reading.sequence, *standards[low][0], *standards[low][1])
        if not (math.isfinite(s_low) and s_low > 0):
            raise ValueError(f'The low standard reads {s_low:.6g} after blank correction; no calibration is possible.')
        local = s_low / low
        y = raw - blank
        corrected = [(x - blank) / local for x in kept] if reading.replicates else []
        above = y > s_low
        if len(_planned_levels(project, reading.element)) == 1:
            notes.append(f'The run has one standard for {reading.element} ({low:g} mg/L): the line goes through the blank and '
                         'this standard' + ('; this result is above it, so it is extrapolated.' if above else '.'))
        else:
            notes.append(ONE_STANDARD_NOTE.format(
                low=low, what=('extrapolated above the checked range.' if above else
                               'at or below it the calculation is the usual one.')))
        return dict(corrected=corrected, kept=ids, removed=removed, initial=initial, final=final,
                    blank=blank, factor=local, level=low, mean=y / local,
                    sd=(sd / local if sd is not None else None), notes=notes, basis=basis,
                    slope=local, intercept=0.0, s_low=s_low, s_high=None, low_level=low, high_level=low,
                    segment='one standard', one_standard=above,
                    low_candidate=None, high_candidate=None, threshold=None)
    if not standards and not any(a.role == 'Standard' and _scope_contains(a, reading.element)
                                 for a in project.assignments.values()):
        if any(a.role == 'Drift solution' for a in project.assignments.values()):
            return _drift_corrected(reading, project, book, kept, ids, removed, initial, final, raw, sd, b0, b1,
                                    notes, basis)
        raise ValueError(f'No standard in this run contains {reading.element}, so Plasmatti cannot correct this result.')
    if len(standards) < 2:
        problems = standard_pair_problems(project, reading.element, reading.channel, first, last, book)
        raise ValueError('No usable pair of a low and a high standard before and after the samples on this wavelength'
                         + (': ' + '; '.join(problems) + '.' if problems else
                            '. Check the standard composition and the standard-blank roles.'))
    levels = sorted(standards)
    low, high = levels[0], levels[-1]
    if project.settings.correction_model == 'two_point':
        s_low = interpolate(reading.sequence, *standards[low][0], *standards[low][1])
        s_high = interpolate(reading.sequence, *standards[high][0], *standards[high][1])
        slope = (s_high - s_low) / (high - low)
        if not (math.isfinite(slope) and slope > 0):
            raise ValueError(f'The high standard does not read higher than the low standard (S_low {s_low:.6g}, '
                             f'S_high {s_high:.6g}); no calibration line is possible.')
        if not (math.isfinite(s_low) and s_low > 0):
            raise ValueError(f'The low standard reads {s_low:.6g} after blank correction; no calibration is possible.')
        intercept = s_low - slope * low

        def concentration(y):
            # Calibration points: the blank (0, 0), the low and the high standard, joined by straight
            # lines. Below the low standard the line runs through zero (= the low standard's factor),
            # so a sample at the blank level stays at zero; above it, the line through both standards.
            return y * low / s_low if y <= s_low else low + (y - s_low) / slope

        y = raw - blank
        lower = y <= s_low
        local = s_low / low if lower else slope
        corrected = [concentration(x - blank) for x in kept] if reading.replicates else []
        avg_corr = concentration(y)
        sd_corr = sd / local if sd is not None else None
        segment = 'zero-low' if lower else 'low-high'
        if straddles_low_standard([x - blank for x in kept] if reading.replicates else [], s_low):
            # The kept replicates lie on both calibration lines. Converting the mean with one line
            # and dividing the SD by one slope would not match the corrected replicates, so the mean
            # and the sample SD are taken from the corrected replicates themselves.
            avg_corr = mean(corrected)
            sd_corr = stdev(corrected)
            segment = 'both'
            basis = 'corrected retained replicates (on both calibration lines)'
            notes.append(f'Replicates on both sides of the low standard (S_low {s_low:.6g}): mean and SD from the '
                         'corrected replicates.')
        return dict(corrected=corrected, kept=ids, removed=removed, initial=initial, final=final,
                    blank=blank, factor=local, level=None, mean=avg_corr, sd=sd_corr, notes=notes, basis=basis,
                    slope=local, intercept=(0.0 if lower else intercept), s_low=s_low, s_high=s_high,
                    low_level=low, high_level=high, segment=segment,
                    low_candidate=None, high_candidate=None, threshold=None)
    factors = {}
    for level in (low, high):
        (p0, v0), (p1, v1) = standards[level]
        factors[level] = finite_positive(interpolate(reading.sequence, p0, v0, p1, v1) / level, 'Standard correction factor')
    threshold = project.settings.high_standard_boundary_fraction * high
    override = assn.standard_overrides.get(reading.element, '')
    if project.settings.correction_model == 'single_standard':
        # Decided on the raw mean (as measured), not on a corrected value, which itself depends on the standard chosen.
        if override in ('low', 'high'):
            level = low if override == 'low' else high
            notes.append(f'Manual {override}-standard choice by the analyst.')
        else:
            level = low if raw <= threshold else high
        factor = factors[level]
        corrected = [(x - blank) / factor for x in kept] if reading.replicates else []
        return dict(corrected=corrected, kept=ids, removed=removed, initial=initial, final=final,
                    blank=blank, factor=factor, level=level, mean=(raw - blank) / factor,
                    sd=(sd / abs(factor) if sd is not None else None), notes=notes, basis=basis,
                    slope=None, intercept=None, low_candidate=(raw - blank) / factors[low],
                    high_candidate=(raw - blank) / factors[high], threshold=threshold)
    lo = (raw - blank) / factors[low]
    hi = (raw - blank) / factors[high]
    lo_ok = lo <= threshold
    hi_ok = hi > threshold
    candidates = dict(low_candidate=lo, high_candidate=hi, threshold=threshold)
    if override in ('low', 'high'):
        level = low if override == 'low' else high
        notes.append(f'Manual {override}-standard regime override; candidates low={lo:.9g}, high={hi:.9g}, threshold={threshold:.9g} mg/L.')
    elif lo_ok != hi_ok:
        level = low if lo_ok else high
    elif project.settings.boundary_policy == 'legacy_low_first':
        level = low if lo_ok else (low if raw - blank <= threshold else high)
        notes.append(f'Boundary ambiguity; explicit legacy fallback applied. Candidates low={lo:.9g}, high={hi:.9g} mg/L.')
    else:
        err = ValueError(f'BOUNDARY_REVIEW: final-result switching is not unique (low candidate {lo:.9g}, high candidate {hi:.9g}, threshold {threshold:.9g} mg/L). Select low/high explicitly on Results; neither candidate is silently accepted.')
        err.candidates = candidates  # type: ignore[attr-defined]
        raise err
    factor = factors[level]
    corrected = [(x - blank) / factor for x in kept] if reading.replicates else []
    # With a shared blank/factor the affine transform of supplied mean/SD is exact.
    avg_corr = (raw - blank) / factor
    sd_corr = sd / abs(factor) if sd is not None else None
    return dict(corrected=corrected, kept=ids, removed=removed, initial=initial, final=final,
                blank=blank, factor=factor, level=level, mean=avg_corr, sd=sd_corr, notes=notes, basis=basis,
                slope=None, intercept=None, **candidates)


@contextlib.contextmanager
def unchanged_on_error(project):
    """Gives the project its readings, extra fields and decisions back when the change inside fails."""
    readings = [(r, {k: list(v) if isinstance(v, list) else v for k, v in r.__dict__.items()}) for r in project.readings]
    extra, log = copy.deepcopy(project.extra_fields), list(project.decision_log)
    try:
        yield
    except Exception:
        for r, old in readings:
            r.__dict__.update(old)
        project.extra_fields, project.decision_log = extra, log
        raise


def _blanks_around(project, book, sequence, channel):
    """The readings of the sample blanks before and after a sample, or [] when there is only one blank for it."""
    try:
        before, after = _bracket_samples(project.assignments, sequence, ('Sample blank', 'Both blanks'), one_side=True)
        return [] if before == after else [book[(b, channel)].raw_mean for b in (before, after)]
    except (KeyError, ValueError):
        return []


def own_unit(project, text):
    """A text about measured concentrations in the unit of this session: an instrument calibrated with solid standards gives
    mg/kg, not mg/L."""
    return text.replace('mg/L', 'mg/kg') if project.settings.sample_type == SOLID_CALIBRATED else text


def _sd_text(sd: Optional[float], value: float, uf: float = 1.0) -> str:
    if sd is None:
        return NO_SD
    return fixed_text(sd, display_decimals(value, uf) + 1)


def analyze(project: Project) -> Analysis:
    """Calculate every result of the run with the project's rules.

    Chooses the wavelengths, corrects each sample with the blanks and standards, tests the replicates, applies
    the dilution (and for solids the mass and volume), compares with the limit, and sets the flags, marks and
    notes. The project is not changed. Returns an Analysis."""
    if project.settings.sample_type not in ('Liquid', 'Solid', SOLID_CALIBRATED):
        raise ValueError('Sample type must be Liquid, Solid or Solid calibrated with solid standards.')
    if project.settings.limit_policy not in ('lab_stored', 'sample_specific'):
        raise ValueError('Unknown reporting-limit policy.')
    if project.settings.statistics_basis not in ('instrument_when_unfiltered', 'exported_replicates'):
        raise ValueError('Unknown statistics basis.')
    if project.settings.reporting_basis not in ('as_weighed', 'dry'):
        raise ValueError('Unknown reporting basis.')
    if project.settings.correction_model not in ('two_point', 'single_standard', 'candidates', 'instrument'):
        raise ValueError('Unknown standard correction model.')
    if project.settings.replicate_rule not in REPLICATE_RULES:
        raise ValueError('Unknown replicate rule.')
    if project.settings.channel_score not in CHANNEL_SCORES:
        raise ValueError('Unknown wavelength score.')
    ctx = CorrectionContext(project)
    selected, scores, notes = choose_channels(project, ctx)
    analysis = Analysis(selected_channels=selected, channel_scores=scores, channel_basis=dict(ctx.channel_basis),
                        calibration_scores=calibration_scores(project),
                        notes=list(project.source_warnings) + list(project.method_notes) + notes)
    book = ctx.book
    all_samples = sorted(a.sequence for a in project.assignments.values() if a.role == 'Sample')
    samples = [project.assignments[i] for i in all_samples if project.assignments[i].report]
    first, last = ctx.first, ctx.last
    solid = project.settings.sample_type == 'Solid'
    calibrated_solid = project.settings.sample_type == SOLID_CALIBRATED
    # An export of another instrument with means only (no replicates at all): said once in the import notes,
    # not marked on every result.
    means_only_export = (bool((project.source_comparison or {}).get('export_profile'))
                         and not any(r.replicates for r in project.readings))
    dry = solid and project.settings.reporting_basis == 'dry'
    if dry:
        analysis.notes.append('Dry-basis reporting selected: mass = weighed mass x (1 - moisture/100).')
    if calibrated_solid:
        analysis.notes.append('Solid calibrated with solid standards: the instrument\'s concentrations are already in the '
                              'solid (mg/kg); only the dilution is applied, no mass or volume.')
    def compute(assn, element, ch):
        r = book.get((assn.sequence, ch))
        cfg = project.channels[ch]
        units = 'mg/kg' if solid or calibrated_solid else 'mg/L'
        flags = []
        notes = []
        value = sd = avg_corr = sd_corr = blank = factor = level = limit = None
        raw = math.nan
        initial = final = math.inf
        ids = []
        removed = []
        corrected = []
        basis = 'unavailable'
        mult = None
        cand = {}
        mass_used = None
        marks = []
        sol = {}
        cal = (None, None)
        reps = list(r.replicates) if r else []
        try:
            if r is None:
                raise ValueError('Selected analytical channel was not measured for this sample.')
            raw = r.raw_mean
            if ch in failed_calibrations(project):
                raise ValueError('The instrument has no calibration line at this wavelength, because the intensity does not '
                                 'increase with the concentration. Choose another wavelength.')
            try:
                d = _correct_sample(r, project, book, first, last, ctx)
            except ValueError as exc:
                cand = getattr(exc, 'candidates', {}) or {}
                raise
            dilution = finite_positive(assn.dilution, 'Additional dilution')
            mult = dilution
            if solid:
                mass = finite_positive(assn.mass_g, 'Sample mass in grams')
                volume = finite_positive(assn.volume_ml, 'Final solution volume in mL')
                if dry:
                    if assn.moisture_pct is None:
                        raise ValueError('Dry-basis reporting is selected but no measured moisture was entered for this sample.')
                    if not math.isfinite(assn.moisture_pct) or not 0 <= assn.moisture_pct < 100:
                        raise ValueError('Moisture must be in [0,100)%.')
                    mass *= 1 - assn.moisture_pct / 100
                elif assn.moisture_pct is not None:
                    notes.append('Moisture is recorded but NOT applied: reporting basis is as-weighed.')
                mass_used = mass
                mult *= volume / mass
            kind = cfg.limit_kind or 'DL'
            limit_notes = []
            all_kept = None                   # the result with all replicates, when the test removed one
            if calibrated_solid:
                limit = cfg.dl_mg_kg              # a limit in the solid, as the instrument's concentrations
            elif solid and project.settings.limit_policy == 'lab_stored':
                limit = cfg.dl_mg_kg
                limit_notes.append(f'{kind}: stored method mg/kg value; not replaced by sample-specific mass/volume scaling.')
                if dry:
                    limit_notes.append('Stored solid reporting limit retained for a dry-basis result; confirm method applicability.')
            else:
                limit = cfg.dl_mg_l
                if solid and limit is not None:
                    limit *= mult
            if limit is not None and not (solid and project.settings.limit_policy == 'sample_specific'):
                if project.settings.dilution_limit_policy == 'scale_with_dilution':
                    limit *= assn.dilution
            # With a limit, the outlier test is used only for results at or above it: decided on the result
            # WITHOUT removal (near zero a high scatter is normal and removal would mean nothing).
            # Without a limit, every result is tested.
            if project.settings.replicate_rule in REPLICATE_RULES and d['removed'] and not excluded_replicates(assn, ch):
                d0 = _correct_sample(r, project, book, first, last, ctx, allow_removal=False)
                test = replicate_test_name(project.settings.replicate_rule)
                all_kept = d0['mean'] * mult
                if limit is not None and all_kept < limit:
                    d = d0
                    d['notes'].append(f'Below the limit: {test} not applied; all replicates kept.')
            cand = {k: d.get(k) for k in ('low_candidate', 'high_candidate', 'threshold')}
            avg_corr, sd_corr = d['mean'], d['sd']
            blank, factor, level = d['blank'], d['factor'], d['level']
            initial, final = d['initial'], d['final']
            ids, removed = d['kept'], d['removed']
            corrected = d['corrected']
            basis = d['basis']
            cal = (d.get('slope'), d.get('intercept'))
            notes.extend(d['notes'])
            notes.extend(limit_notes)
            value = avg_corr * mult
            sd = sd_corr * mult if sd_corr is not None else None
            if not math.isfinite(value) or (sd is not None and not math.isfinite(sd)):
                raise ValueError('Nonfinite calculated result.')
            if not reps and not means_only_export:
                flags.append('SUMMARY_ONLY')
            if sd is None:
                flags.append('MISSING_SD')
            if any('Boundary ambiguity' in x or 'regime override' in x for x in notes):
                flags.append('REVIEW')
            if d.get('one_standard'):
                flags.append('ONE_STANDARD')
            if any(n.startswith('The standard blank ') and 'were corrected with the standard blank' in n for n in d['notes']):
                flags.append('OTHER_BLANK')
            below = False
            if limit is None:
                flags.append('MISSING_' + kind)
                if avg_corr <= 0:
                    flags.append('NEGATIVE')
                    notes.append('The result is zero or negative, and there is no reporting limit to compare it with.')
            else:
                finite_positive(limit, 'Reporting limit')
                below = value < limit
                if below:
                    flags.append('BELOW_' + kind)
                    if all_kept is not None and all_kept >= limit:
                        flags.append('BELOW_BY_TEST')
                        notes.append(f'With all replicates, the result would be {all_kept:.4g} {"mg/kg" if solid else "mg/L"}, which is '
                                     'not below the limit. Check the replicates.')
            if not below:
                if sd_corr is not None and avg_corr and 100 * sd_corr / abs(avg_corr) > CORRECTED_RSD_LIMIT:
                    # the replicates agree as measured, but after the blank is subtracted the result is imprecise
                    flags.append('HIGH_CORRECTED_RSD')
                    notes.append(('The RSD of the replicates is ' if d.get('uncorrected') else
                                  'After the correction, the RSD of the replicates is ') +
                                 f'{100 * sd_corr / abs(avg_corr):.3g} %: more than {CORRECTED_RSD_LIMIT:g} %. The result is '
                                 'imprecise.')
            near = d.get('checked_blank')
            own = cfg.dl_mg_kg if calibrated_solid else cfg.dl_mg_l
            if near is not None and abs(near) > max(own or 0.0, 0.10 * abs(avg_corr)):
                marks.append('BLANK_OFF')
                notes.append(f'{BLANK_OFF_START}: it reads {near:.4g} mg/L at this sample, more than '
                             + (f'the limit ({own:g} mg/L) and more than ' if own is not None else '')
                             + '10 % of the result; the result may be biased.')
            pair = [] if d.get('uncorrected') else _blanks_around(project, book, assn.sequence, ch)
            if pair and not below and abs(pair[0] - pair[1]) > max(own or 0.0, 0.10 * abs(avg_corr)):
                marks.append('BLANKS_DIFFER')
                notes.append(f'The sample blanks before and after this sample are different: {pair[0]:.4g} and {pair[1]:.4g} mg/L. The '
                             'difference is more than '
                             + (f'the limit ({own:g} mg/L) and more than ' if own is not None else '')
                             + '10 % of the result; the result may be biased.')
            top = max(_for_sample(ctx, assn.sequence).standards(element, ch) or [0])
            if top and avg_corr > top:
                notes.append(f'Above the highest standard: {avg_corr:.4g} mg/L in the measured solution is more than the '
                             f'{top:g} mg/L standard (extrapolated; dilute and measure again).')
                marks.append('ABOVE_RANGE')
            kept_top = calibration.highest_kept(project, ch)
            if kept_top and avg_corr > kept_top and 'ABOVE_RANGE' not in marks:
                notes.append(f'Above the highest standard: {avg_corr:.4g} mg/L in the measured solution is more than the '
                             f'{kept_top:g} mg/L calibration standard, the highest one that was not left out (extrapolated).')
                marks.append('ABOVE_RANGE')
            off = _standards_off(d, _for_sample(ctx, assn.sequence).standards(element, ch))
            if off:
                marks.append('STANDARD_OFF')
                notes.extend(off)
            if limit is not None and ((project.extra_fields or {}).get(spectra.SPECTRAL_KEY) or {}).get(ch):
                marks.append('LIMIT_WINDOW')
                notes.append(f'The {kind} of this wavelength was determined with the instrument\'s integration window; '
                             'the wavelength was worked out again with another window (see the notes), which can change '
                             'its sensitivity and blank noise. Confirm that the limit still applies.')
            if solid:
                sol = _solution_block(avg_corr, sd_corr, dilution, cfg, project.settings.dilution_limit_policy)
        except (ValueError, TypeError, ZeroDivisionError, OverflowError) as exc:
            flags.insert(0, 'BLOCKED')
            notes.append(str(exc))
        notes = [own_unit(project, n) for n in notes]
        status = ' + '.join(flags) if flags else 'OK'
        units = report_unit(project.settings)
        uf = unit_choices(project.settings.sample_type)[units]
        solution_c = avg_corr
        if uf != 1.0:
            value = value * uf if value is not None else None
            sd = sd * uf if sd is not None else None
            limit = limit * uf if limit is not None else None
        if 'BLOCKED' in flags:
            display, sd_display = NOT_CALCULATED, NO_SD
        elif any(f.startswith('BELOW_') for f in flags):
            if solid and project.settings.limit_policy == 'sample_specific':
                # a limit calculated for this sample (LOQ x V / m x d): rounded with the result rule
                display, sd_display = '<' + format_sample_limit(limit, uf), NO_SD
            else:
                display, sd_display = '<' + format_dl(limit), NO_SD
        else:
            display = format_report(value, uf=uf)
            sd_display = _sd_text(sd, value, uf)
        return Result(
            assn.sequence, assn.position, assn.sample_id,
            assn.report_name.strip() or assn.sample_id, element, ch, raw, avg_corr, sd_corr, value, sd, units, display, sd_display,
            limit, initial, final, len(reps), len(ids), ids, removed, reps, corrected, blank, factor, level, assn.dilution, status,
            notes=notes, flags=flags, limit_kind=cfg.limit_kind, limit_policy=project.settings.limit_policy,
            statistics_basis=basis, corrected_rsd=(100 * sd_corr / abs(avg_corr) if sd_corr is not None and avg_corr else None),
            source=r.source if r else '', category=result_category(flags),
            solution_value=sol.get('value'), solution_sd=sol.get('sd'), solution_limit=sol.get('limit'),
            solution_reported=sol.get('reported', ''), solution_sd_display=sol.get('sd_display', ''),
            low_candidate_mg_l=cand.get('low_candidate'), high_candidate_mg_l=cand.get('high_candidate'),
            regime_threshold_mg_l=cand.get('threshold'), mass_used_g=mass_used,
            volume_ml=assn.volume_ml if solid else None,
            correction_model=project.settings.correction_model, cal_slope=cal[0], cal_intercept=cal[1],
            solution_mg_l=solution_c, replicate_rule=project.settings.replicate_rule, marks=marks)

    for assn in samples:
        for element, ch in sorted(selected.items()):
            analysis.results.append(compute(assn, element, ch))
    _wavelength_fallback(project, analysis, samples, compute, book)
    _dilution_choice(analysis, ctx)
    analysis.standard_checks = standard_checks(ctx, selected)
    return analysis


# The same sample measured at more than one dilution.
DILUTION_AGREEMENT = 0.10     # two dilutions inside the range "agree" when they differ by at most 10 %


def dilution_groups(results) -> Dict[str, List[int]]:
    """Measurements of the same sample at different dilutions: the names are the same apart from a
    dilution mark at the end ("LC 27", "LC 27 100x") and the dilutions differ. {name: [sequences]}."""
    names = {}
    for r in results:
        names.setdefault(r.sequence, (r.report_name, r.applied_dilution))
    groups = defaultdict(list)
    for q, (name, _) in names.items():
        groups[importers.normalized_name(preparation.dilution_mark(name)[0])].append(q)
    out = {}
    for key, seqs in groups.items():
        if len(seqs) < 2:
            continue
        marked = any(preparation.dilution_mark(names[q][0])[1] is not None for q in seqs)
        dilutions = [names[q][1] for q in seqs]
        if marked and len(set(dilutions)) == len(dilutions):
            out[preparation.dilution_mark(names[min(seqs, key=lambda q: names[q][1])][0])[0]] = sorted(seqs, key=lambda q: names[q][1])
    return out


DILUTION_CHECK_FACTOR = 25    # a dilution can check another one only when it reads at least 25 times the limit
NOT_CHECKED_START = 'Not checked with another dilution'
NO_DILUTION_RECOMMENDED = 'no dilution is recommended'


def _dilution_choice(analysis, ctx):
    """The recommended result (marked with a star) of each element for a sample measured at more than one dilution. All dilutions
    are reported; the star is only advice.
    0. When the least diluted result is below the limit, it is recommended: a dilution has a higher limit and multiplies the
       small errors of the blank. When a dilution is above its own limit then, the two contradict each other: no star,
       and the result needs attention.
    1. Of the results inside the calibration range and above the limit, the least diluted is compared with the next
       more diluted one. When they agree within 10 %, the less diluted one is recommended; when they do not (a sign of a
       matrix effect), the comparison goes on from the more diluted one. The more diluted solution must read at
       least 25 times the limit, otherwise it cannot check the other one: the result reached is then recommended and
       noted as not checked.
    2. Otherwise, when all are above the highest standard, the one whose reading is nearest the highest
       standard (the smallest extrapolation; marked above the range).
    3. Otherwise the least diluted (a result below the limit then has the lowest limit).
    A recommended result that differs by more than 10 % from another comparable dilution needs attention."""
    groups = dilution_groups(analysis.results)
    if not groups:
        return
    by_key = {(r.sequence, r.element): r for r in analysis.results}
    elements = sorted({r.element for r in analysis.results})
    limit_pct = f'{100 * DILUTION_AGREEMENT:.0f}'

    def usable(r):
        return 'BLOCKED' not in r.flags and r.report_value is not None

    def below(r):
        return any(f.startswith('BELOW_') for f in r.flags)

    def above(r):
        return 'ABOVE_RANGE' in (r.marks or [])

    def label(r):
        return f'{r.sample_id} (dilution {r.applied_dilution:g})'

    def can_check(r):
        """The solution of this result reads far enough above the limit to check another dilution."""
        cfg = ctx.project.channels.get(r.channel)
        limit = None if cfg is None else (cfg.dl_mg_kg if ctx.project.settings.sample_type == SOLID_CALIBRATED else cfg.dl_mg_l)
        return limit is not None and r.corrected_mean_mg_l is not None and r.corrected_mean_mg_l >= DILUTION_CHECK_FACTOR * limit

    def difference(a, b):
        x, y = a.report_value, b.report_value
        diff = abs(x - y) / max(abs(x), abs(y)) if max(abs(x), abs(y)) > 0 else 0.0
        pct = f'{100 * diff:.0f}'
        if pct == limit_pct:
            pct = f'{100 * diff:.1f}'              # 10.1 %, not "10 % (more than 10 %)"
        return diff, pct

    def distance(r):
        top = max(_for_sample(ctx, r.sequence).standards(r.element, r.channel) or [0]) or None
        c = r.corrected_mean_mg_l
        return abs(c - top) if top and c is not None else math.inf
    for name, seqs in groups.items():
        for element in elements:
            rs = [by_key[(q, element)] for q in seqs if (q, element) in by_key]      # from the least diluted
            if len(rs) < 2:
                continue
            for r in rs:
                r.dilution_group = name
                r.dilution_used = False
            inside = [r for r in rs if usable(r) and not below(r) and not above(r)]
            over = [r for r in rs if usable(r) and above(r) and not below(r)]
            rest = [r for r in rs if usable(r)]
            check, contradict = '', []
            if rest and below(rest[0]) and not above(rest[0]):
                chosen = rest[0]
                why = 'the least diluted result; it is below the limit, and a dilution has a higher limit'
                contradict = [r for r in rest[1:] if not below(r)]      # a dilution cannot contain more than the sample
            elif inside:
                k, agreed = 0, None
                while k + 1 < len(inside) and can_check(inside[k + 1]):
                    diff, pct = difference(inside[k], inside[k + 1])
                    if diff <= DILUTION_AGREEMENT + 1e-12:
                        agreed = (inside[k + 1], pct)
                        break
                    k += 1
                chosen = inside[k]
                why = ('the least diluted result inside the calibration range and above the limit' if k == 0 else
                       'the less diluted results inside the calibration range differ from the next dilution by more than '
                       f'{limit_pct} %')
                if agreed:
                    check = f'It agrees within {limit_pct} % with {label(agreed[0])} ({agreed[1]} %).'
                elif len(inside) == 1:
                    check = (f'{NOT_CHECKED_START}: no other dilution is inside the calibration range and above the limit.')
                elif k + 1 < len(inside):
                    check = (f'{NOT_CHECKED_START}: {label(inside[k + 1])} reads less than {DILUTION_CHECK_FACTOR} times the '
                             'limit (or has no limit).')
                else:
                    check = f'{NOT_CHECKED_START}: no more diluted result is inside the calibration range.'
            elif over and len(over) == len(rest):
                chosen = min(over, key=distance)
                why = 'all are above the highest standard, and this one is nearest to it'
            elif rest:
                chosen = rest[0]
                why = 'the least diluted (none is inside the calibration range and above the limit)'
            else:
                # no dilution gave a result (F10)
                chosen = rs[0]
                why = 'no dilution gave a result'
            chosen.dilution_used = True
            others = [r for r in rs if r is not chosen]
            if usable(chosen) and not contradict:
                chosen.marks.append('RECOMMENDED')
            chosen.dilution_note = ((f'For {name}, {NO_DILUTION_RECOMMENDED}: {label(chosen)} is below the limit, but a dilution is above '
                                     'its limit. Check the names, the dilutions and the blanks.' if contradict else
                                     f'Recommended dilution of {name}: {label(chosen)}, {why}.') + (f' {check}' if check else '')
                                    + ' All dilutions: ' + '; '.join(f'{label(r)} {r.reported} {r.units}' for r in rs) + '.')
            chosen.notes.insert(0, chosen.dilution_note)
            for r in others:
                r.dilution_note = (f'The dilutions of {name} do not agree, so none is recommended.' if contradict else
                                   f'Another dilution of {name} is recommended: {label(chosen)}, {why}.')
                r.notes.insert(0, r.dilution_note)
            if contradict:
                chosen.flags.append('DILUTIONS_DIFFER')
                chosen.category = result_category(chosen.flags)
                chosen.status = ' + '.join(chosen.flags)
            elif chosen in inside:
                # the recommended result against every other dilution that can be compared with it (V6)
                differ = []
                for other in inside:
                    if other is chosen or not can_check(other):
                        continue
                    diff, pct = difference(chosen, other)
                    if diff > DILUTION_AGREEMENT + 1e-12:
                        differ.append((other, pct))
                if differ:
                    chosen.flags.append('DILUTIONS_DIFFER')
                    chosen.category = result_category(chosen.flags)
                    chosen.status = ' + '.join(chosen.flags)
                    chosen.notes.insert(1, f'The dilutions differ by more than {limit_pct} % from the recommended '
                                           f'{label(chosen)} {chosen.reported} {chosen.units}: '
                                           + '; '.join(f'{label(o)} {o.reported} {chosen.units} ({pct} %)' for o, pct in differ)
                                           + '. This can be a matrix effect.')


# Another wavelength for a sample without a value on the chosen one.
FALLBACK_MIN_SAMPLES = 5      # samples above the limit, inside the range and without high scatter on both wavelengths
FALLBACK_TOLERANCE = 0.10     # median ratio within 0.90-1.10, and "agree" means within 10 %
FALLBACK_SHARE = 0.75         # at least 75 % of the compared samples agree


def _no_sample_value(reading) -> bool:
    """True when the instrument gave no usable value for this sample on this wavelength
    (not measured, an instrument error such as saturation, or an empty cell)."""
    return reading is None or bool(reading.instrument_error) or (not reading.replicates and reading.instrument_mean is None)


def _comparable(res) -> bool:
    return ('BLOCKED' not in res.flags and not any(f.startswith('BELOW_') for f in res.flags)
            and res.dl is not None                      # a sample counts only when its wavelength has a limit
            and 'HIGH_RSD' not in res.flags             # nor with high scatter, nor above the highest standard (V14)
            and 'HIGH_CORRECTED_RSD' not in res.flags
            and 'ABOVE_RANGE' not in (res.marks or [])
            and res.corrected_mean_mg_l is not None and res.corrected_mean_mg_l > 0)


def wavelength_agreement(chosen: Dict[int, 'Result'], other: Dict[int, 'Result'], exclude=()) -> Dict[str, Any]:
    """How well another wavelength agrees with the chosen one on the samples of the session
    that are above the limit, not above the highest standard and without high scatter on both (_comparable).
    ok=True when all three agreement rules are met."""
    ratios = [other[q].corrected_mean_mg_l / a.corrected_mean_mg_l for q, a in chosen.items()
              if q not in exclude and q in other and _comparable(a) and _comparable(other[q])]
    n = len(ratios)
    out = {'n': n, 'median': median(ratios) if ratios else None,
           'share': (sum(abs(x - 1) <= FALLBACK_TOLERANCE + 1e-12 for x in ratios) / n) if n else 0.0}
    if n < FALLBACK_MIN_SAMPLES:
        out['ok'] = False
        count = 'no sample is' if n == 0 else f'only {n} sample{"" if n == 1 else "s"} {"is" if n == 1 else "are"}'
        out['reason'] = (f'{count} above the limit, not above the highest standard and without high scatter on both '
                         f'wavelengths, and at least {FALLBACK_MIN_SAMPLES} are needed to compare them')
    elif abs(out['median'] - 1) > FALLBACK_TOLERANCE + 1e-12:
        out['ok'] = False
        out['reason'] = (f'it reads {out["median"]:.2f} times the chosen wavelength on the other samples (median of {n}; '
                         f'between {1 - FALLBACK_TOLERANCE:.2f} and {1 + FALLBACK_TOLERANCE:.2f} is needed)')
    elif out['share'] < FALLBACK_SHARE - 1e-12:
        out['ok'] = False
        out['reason'] = (f'only {100 * out["share"]:.0f} % of the {n} compared samples agree within '
                         f'{100 * FALLBACK_TOLERANCE:.0f} % (at least {100 * FALLBACK_SHARE:.0f} % is needed)')
    else:
        out['ok'] = True
        out['reason'] = ''
    return out


def _wavelength_fallback(project, analysis, samples, compute, book):
    """A sample without a value on the chosen wavelength is calculated on the next wavelength of the
    same element (method order, then score) when that wavelength has usable standards, has a value for
    the sample, and agrees with the chosen one on the other samples of the session. The result is marked
    OTHER_WAVELENGTH (needs attention). No other result changes."""
    by_seq = {a.sequence: a for a in samples}
    for element, chosen in sorted(analysis.selected_channels.items()):
        if analysis.channel_scores.get(chosen) is None or project.channels[chosen].manual_select:
            continue
        index = {res.sequence: i for i, res in enumerate(analysis.results) if res.element == element}
        a_res = {q: analysis.results[i] for q, i in index.items()}
        missing = [q for q, res in a_res.items() if 'BLOCKED' in res.flags and _no_sample_value(book.get((q, chosen)))]
        if not missing:
            continue
        others = sorted((c for c, cfg in project.channels.items()
                         if cfg.enabled and c != chosen and split_channel(c)[0] == element
                         and analysis.channel_scores.get(c) is not None),
                        key=lambda c: ((0, analysis.calibration_scores[c]['score'], c)
                                       if analysis.channel_basis.get(element) == 'calibration'
                                       and c in analysis.calibration_scores else
                                       (project.channels[c].preference_order or 999, analysis.channel_scores[c], c)))
        if not others:
            for q in missing:
                a_res[q].notes.append(f'No other wavelength of {element} has usable standards, so none could be used instead.')
            continue
        tried = []
        for other in others:
            b_res = {q: compute(by_seq[q], element, other) for q in a_res}
            tried.append((other, b_res, wavelength_agreement(a_res, b_res, set(missing))))
        for q in missing:
            reasons = []
            for other, b_res, ag in tried:
                rb = b_res[q]
                if 'BLOCKED' in rb.flags:
                    reasons.append(f'{other} has no usable value for this sample either')
                    continue
                if not ag['ok']:
                    reasons.append(f'{other}: {ag["reason"]}')
                    continue
                rb.flags.append('OTHER_WAVELENGTH')
                rb.category = result_category(rb.flags)
                rb.status = ' + '.join(rb.flags)
                reading = book.get((q, chosen))
                err = reading.instrument_error if reading is not None else ''
                why = (' (it was not measured)' if reading is None
                       else '' if not err or 'unavailable' in err
                       else f' ({err.rstrip(".")})')
                rb.notes.insert(0, f'Calculated on {other} because {chosen} has no value for this sample{why}. '
                                   f'The two wavelengths agree on the other samples of this session: {ag["n"]} samples above '
                                   f'the limit on both, median ratio {ag["median"]:.3f}, {100 * ag["share"]:.0f} % within '
                                   f'{100 * FALLBACK_TOLERANCE:.0f} %.')
                analysis.results[index[q]] = rb
                break
            else:
                a_res[q].notes.append('Another wavelength was not used: ' + '; '.join(reasons) + '.')


def _solution_block(avg_corr, sd_corr, dilution, cfg, dilution_limit_policy):
    """Digest-solution mg/L values for a solid sample (the mg/L block of the report).

    Same censoring rule as a liquid result: compared with the channel's mg/L
    limit, scaled by the additional dilution when that policy is selected.
    """
    value = avg_corr * dilution
    sd = sd_corr * dilution if sd_corr is not None else None
    limit = cfg.dl_mg_l
    if limit is not None and dilution_limit_policy == 'scale_with_dilution':
        limit *= dilution
    if limit is not None and value < limit:
        reported, sd_display = '<' + format_dl(limit), NO_SD
    else:
        reported, sd_display = format_report(value), _sd_text(sd, value)
    return {'value': value, 'sd': sd, 'limit': limit, 'reported': reported, 'sd_display': sd_display}


def load_method_config(path: str, channels: Dict[str, ChannelSetting]) -> int:
    """Import an XLS/XLSX/CSV method table as a COMPLETE replacement of ``channels``.

    Validated before anything changes; channels the table does not define are
    reset to unresolved (no preference/limit). Manual choices are cleared.
    """
    imported = methods.read_method_file(path)
    new, matched = methods.replace_channel_settings(channels, imported, method_label=Path(path).stem)
    channels.clear()
    channels.update(new)
    return len(matched)


def export_method_template(path: str, channels: Dict[str, ChannelSetting]):
    """Write the wavelength settings (preference and limits) to a CSV file that can be edited and read back as a
    method table."""
    with open(path, 'w', encoding='utf-8-sig', newline='') as fh:
        wr = csv.writer(fh)
        wr.writerow(['channel', 'preference_order', 'dl_mg_l', 'dl_mg_kg', 'limit_kind'])
        for ch, cfg in sorted(channels.items()):
            wr.writerow([ch, cfg.preference_order or '', cfg.dl_mg_l if cfg.dl_mg_l is not None else '',
                         cfg.dl_mg_kg if cfg.dl_mg_kg is not None else '', cfg.limit_kind])


def generate_demo_csv(folder: str) -> str:
    """Deterministic, explicitly SIMULATED unit-test fixture (not the GUI/CLI demo)."""
    os.makedirs(folder, exist_ok=True)
    p = os.path.join(folder, 'Plasmatti_SIMULATED_demo.csv')
    headings = ['sequence', 'position', 'sample_id', 'channel', 'rep1', 'rep2', 'rep3', 'rep4', 'rep5']
    groups = [
        (1, 'HNO3 1.5%', {'Ca 317.933 axial': 0.02, 'Fe 238.204 radial': 0.01}),
        (2, 'Multi 1 ppm', {'Ca 317.933 axial': 1.04, 'Fe 238.204 radial': 0.99}),
        (3, 'Multi 20 ppm', {'Ca 317.933 axial': 20.2, 'Fe 238.204 radial': 19.7}),
        (4, 'Blank 1', {'Ca 317.933 axial': 0.03, 'Fe 238.204 radial': 0.02}),
        (5, 'Sample A', {'Ca 317.933 axial': 8.0, 'Fe 238.204 radial': 0.65}),
        (6, 'Sample B', {'Ca 317.933 axial': 14.0, 'Fe 238.204 radial': 0.90}),
        (7, 'Blank 2', {'Ca 317.933 axial': 0.05, 'Fe 238.204 radial': 0.03}),
        (8, 'HNO3 1.5%', {'Ca 317.933 axial': 0.04, 'Fe 238.204 radial': 0.02}),
        (9, 'Multi 1 ppm', {'Ca 317.933 axial': 1.02, 'Fe 238.204 radial': 1.03}),
        (10, 'Multi 20 ppm', {'Ca 317.933 axial': 19.9, 'Fe 238.204 radial': 20.1}),
    ]
    with open(p, 'w', encoding='utf-8', newline='') as fh:
        wr = csv.writer(fh)
        wr.writerow(headings)
        for seq, sample, chans in groups:
            for ch, val in chans.items():
                vals = [val * factor for factor in (0.995, 1.002, 1.001, 0.998, 1.004)]
                if sample == 'Sample B' and ch.startswith('Fe'):
                    vals[-1] = val * 1.70  # intentional outlier for QC demonstration
                wr.writerow([seq, seq, sample, ch] + [f'{v:.7f}' for v in vals])
    return p


def make_project(readings: Sequence[Reading], paths: Sequence[str] = (), demo: bool = False,
                 warnings: Sequence[str] = (), source_comparison: Optional[dict] = None) -> Project:
    """Build a project: source hashes, method/sample-type recognition, identification."""
    project = Project(list(readings), _initial_assignments(readings), lines_for_run(readings),
                      source_paths=list(paths), demo=demo, source_warnings=list(warnings))
    project.source_manifest = [{'path': os.path.basename(str(p)), 'sha256': checksum(str(p))} for p in paths if os.path.isfile(p)]
    project.source_comparison = dict(source_comparison or {})
    pass
    pass
    importers.configure_project(project)
    day = project.source_comparison.get('instrument_session') or {}
    database = next((str(p) for p in paths if winlab_db.is_instrument_database(p)), None) if day else None
    if database:
        # the calibration standards, for choosing the wavelengths; kept in the project, so it can be reopened without the database
        project.extra_fields[READBACK_KEY], failed = spectra.calibration_of_day(database, day['key'])
        if failed:
            project.extra_fields[FAILED_KEY] = failed
    if project.source_comparison.get('solid_calibrated'):
        project.settings.sample_type = SOLID_CALIBRATED
        project.settings.sample_type_source = 'the export gives concentrations in the solid sample'
    identification.identify(project)
    return project


# Modules that use this one too: imported at the end, so that importing either first works.
from . import methods
from . import calibration
from . import spectra
from . import importers
from . import preparation
from . import identification  # noqa: E402
from . import winlab_db  # noqa: E402
