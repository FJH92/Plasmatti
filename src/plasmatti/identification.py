"""Identifying samples, blanks and standards, and checking that a run can be calculated."""
from __future__ import annotations

from collections import Counter
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
import copy
import hashlib
import json
import math
import re
import unicodedata
from statistics import median

from . import resources
from . import calibration
from . import core
from . import methods
from . import spectra
from . import importers
from . import preparation
from . import dissolution_files
from . import wording


# Automatic identification with exception-only review.
#
# This module is the ONE identification service. make_project(), the GUI, the
# CLI and the compatibility wrapper core.auto_assign() all use identify().
#
# Identification is deterministic and separate from numerical QC. Nothing here
# changes Reading records, infers concentrations, or substitutes missing blanks.
# Several blocks of samples are supported, each between its own two sample blanks
# (sample_blocks); the standards stand before the first and after the last block. Corrections still use sequence,
# not autosampler position. Decisions are bound to the imported measurements.

ROLE_FIELDS = ('sample_id', 'role', 'standard_level', 'standard_element',
               'standard_multipliers', 'scope_source')
ELEMENTS = set('H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og'.split())
SIGNATURE_SCHEMA = 2
_LIBRARY = None


def forget_library():
    """Read the method library again at its next use (after the user added a limit table)."""
    global _LIBRARY
    _LIBRARY = None


def library():
    """The method library, read once and kept."""
    global _LIBRARY
    if _LIBRARY is None:
        _LIBRARY = methods.load_library()
    return _LIBRARY


def normalized(text):
    """Text with Unicode normalized, spaces collapsed and case folded, for comparing names."""
    text = unicodedata.normalize('NFKC', str(text))
    return re.sub(r'\s+', ' ', text).strip().casefold()


def digest(value):
    """SHA-256 of a value written as sorted JSON: a checksum that does not depend on dictionary order."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


utc_now = core.utc_now


def grouped_readings(project):
    """The readings of the project grouped by sequence number."""
    groups = defaultdict(list)
    for reading in project.readings:
        groups[reading.sequence].append(reading)
    return dict(groups)


def _signature_v1(project):
    """Earlier development algorithm, kept ONLY to recognize decisions saved by development builds."""
    return digest({'records': [asdict(r) for r in sorted(
        project.readings, key=lambda r: (r.sequence, r.channel))],
        'sources': project.source_manifest})


def identity_signature(project):
    """Content fingerprint of the imported records and source hashes.

    Includes every value as well as identities: a same-named NEW run must never
    inherit confirmations of an old run. Built from plain tuples rather than
    deep-copied dataclasses (measured ~4x faster than the earlier algorithm on a 21,888-record
    run). This is an identifier, not anonymization.
    """
    h = hashlib.sha256()
    # A wavelength worked out again from the spectra is the same run: its fingerprint uses the instrument's values.
    windows = (getattr(project, 'extra_fields', None) or {}).get(spectra.SPECTRAL_KEY) or {}
    for r in sorted(project.readings, key=lambda r: (r.sequence, r.channel)):
        rec = windows.get(r.channel)
        old = rec['original'].get(str(r.sequence)) if rec else calibration.original_values(project, r)
        if old is None:
            values = [r.replicates, r.instrument_mean, r.instrument_sd, r.instrument_rsd, r.calibration_mean, r.import_notes]
        else:
            values = [old['replicates'], old['instrument_mean'], old['instrument_sd'], old['instrument_rsd'],
                      old['calibration_mean'], [n for n in r.import_notes if not rec or n != rec['note']]]
        h.update(json.dumps([r.sequence, r.position, r.sample_id, r.channel, values[0], values[1],
                             values[2], values[3], r.instrument_error, r.source, r.acquisition_time,
                             r.replicate_times, r.exported_replicate_count, values[4], r.sequence_inferred,
                             r.mapped_sample_id, r.summary_source, values[5]],
                            ensure_ascii=False, default=str).encode('utf-8'))
        h.update(b'\n')
    h.update(json.dumps(project.source_manifest, sort_keys=True, default=str).encode('utf-8'))
    return 'v2:' + h.hexdigest()


def state_for(project):
    """The identification state of the project (overrides, acknowledgements, events) for its current inputs.

    When the imported readings have changed since the state was saved, a new empty state is started, so
    that old answers are not applied to other data."""
    signature = identity_signature(project)
    state = project.automatic_run
    if isinstance(state, dict) and state.get('signature') and state.get('signature') != signature:
        # Decisions saved by development builds used the older fingerprint; accept them once
        # if the imported records are unchanged, then store the new one.
        if not str(state['signature']).startswith('v2:') and state['signature'] == _signature_v1(project):
            state['signature'] = signature
            state['schema'] = SIGNATURE_SCHEMA
            state.setdefault('events', []).append({'action': 'signature_migrated_from_development_build', 'time': core.utc_now()})
    if not isinstance(state, dict) or state.get('signature') != signature:
        legacy = isinstance(state, dict) and bool(state.get('legacy_pending'))
        state = {'schema': SIGNATURE_SCHEMA, 'signature': signature, 'overrides': {},
                 'source_acknowledgement': '', 'method_acknowledgement': '',
                 'legacy_pending': legacy, 'events': []}
        project.automatic_run = state
    return state


def valid_scope(scope):
    """True when `scope` is "*" or a list of known element symbols such as "Ca,Fe"."""
    if scope == '*':
        return True
    if not re.fullmatch(r'[A-Z][a-z]?(?:[,;+\s]+[A-Z][a-z]?)*', scope):
        return False
    return all(x in ELEMENTS for x in re.split(r'[,;+\s]+', scope))


def validate_standard(assignment):
    """Check a standard's concentration, elements and multipliers; raise ValueError with a message if one is wrong."""
    core.finite_positive(assignment.standard_level, 'The concentration of the standard')
    if not valid_scope(assignment.standard_element):
        raise ValueError('Enter the elements of this standard, for example Ca and Fe.')
    for element, factor in assignment.standard_multipliers.items():
        if element not in ELEMENTS:
            raise ValueError('Unknown element in standard multipliers: ' + element)
        if not core._scope_contains(assignment, element):
            raise ValueError('Multiplier is outside the standard composition: ' + element)
        core.finite_positive(factor, element + ' nominal concentration multiplier')


# Names of blanks, written in many ways: "Blank samples", "sampleblank", "sample-blank", "Blank (std)", "stdblank",
# and common misspellings. Only a name made of these words alone (with at most one number at the end) is a blank,
# so "Blank spike", "Blank QC" or "Black liquor" are never taken as blanks ("black" is deliberately not a spelling).
_BLANK_WORDS = {'blank', 'blnak', 'balnk', 'blakn', 'blnk', 'blamk', 'blanl'}
_SAMPLE_WORDS = {'sample', 'smaple', 'sampel', 'sapmle', 'samlpe', 'saple', 'smple'}
_STD_WORDS = {'std', 'standard', 'stnadard', 'standrad', 'stadard'}
_FILLER_WORDS = {'for', 'the', 'of', 'before', 'after'}


def _blank_vocab():
    vocab = {}
    for kind, words in (('blank', _BLANK_WORDS), ('sample', _SAMPLE_WORDS), ('std', _STD_WORDS)):
        for w_ in words:
            vocab[w_] = kind
            vocab[w_ + 's'] = kind
    for w_ in _FILLER_WORDS:
        vocab[w_] = 'filler'
    return vocab


_BLANK_VOCAB = _blank_vocab()


def _split_words(token):
    """Split a run of letters into known words ("sampleblank" -> sample, blank); None when it cannot be done."""
    best = {0: []}
    for i in range(1, len(token) + 1):
        for j in range(max(0, i - 9), i):
            if j in best and token[j:i] in _BLANK_VOCAB:
                best[i] = best[j] + [_BLANK_VOCAB[token[j:i]]]
                break
    return best.get(len(token))


def _blank_label_kind(label):
    """'Sample blank', 'Standard blank' or None for a name that consists only of blank words."""
    low = unicodedata.normalize('NFKC', preparation.dilution_mark(label)[0]).casefold()      # "Blank 1 100x" is a blank
    tokens = re.findall(r'[a-z]+|\d+', low)
    if not tokens or re.search(r'[^a-z0-9\s\-_.,;:/()\[\]#%]', low):
        return None
    numbers = [i for i, t in enumerate(tokens) if t.isdigit()]
    if len(numbers) > 1 or (numbers and numbers[0] != len(tokens) - 1):
        return None
    kinds = []
    for t in tokens:
        if t.isdigit():
            continue
        parts = _split_words(t)
        if parts is None:
            return None
        kinds += parts
    if 'blank' not in kinds:
        return None
    if 'std' in kinds:
        return None if 'sample' in kinds else 'Standard blank'
    return 'Sample blank'


def classify_label(label, lib=None):
    """Return kind, prepared level, composition, multipliers, evidence.

    Acid STD suffixes alone are NOT roles: real archive styles use STD 2
    as either a cleanup vial or the second correcting blank. The position
    relative to the standard region resolves the role, not the number.
    """
    lib = lib or library()
    label = unicodedata.normalize('NFKC', str(label)).strip()
    low = normalized(label)
    blank_kind = _blank_label_kind(label)
    if blank_kind == 'Sample blank':
        return 'Sample blank', None, '?', {}, 'Explicit sample-blank label'
    if blank_kind == 'Standard blank':
        return 'Standard blank', None, '?', {}, 'Explicit standard-blank label'
    if re.fullmatch(r'(?:sample[s]?\s+)?blank\s*(?:\d+|before|after)?', low):
        return 'Sample blank', None, '?', {}, 'Explicit sample-blank label'
    if re.fullmatch(r'(?:standard|std\.?)\s+blank\s*(?:\d+|before|after)?', low):
        return 'Standard blank', None, '?', {}, 'Explicit standard-blank label'
    if re.fullmatch(r'(?:rinse|cleaning|cleanup)(?:\s+(?:solution|before|after|\d+))*', low):
        return 'Ignore', None, '?', {}, 'Explicit rinse/cleaning label'
    if re.match(r'^(?:hno\s*3|nitric\s+acid|hcl\b|hydrochloric\s+acid)', low):
        tail = re.sub(r'\s+', ' ', re.sub(r'[(),;]', ' ', low)).strip()
        if re.search(r'\bsamples?\s*(?:and|&|\+|/)?\s*(?:std\.?|standards?)\s*(?:\d+)?$', tail):
            # "HNO3 1.5% samples, std": the acid after the samples, used for the samples and
            # for the standards after them.
            return 'Both blanks', None, '?', {}, 'Explicit acid-for-samples-and-standards label'
        if re.search(r'\bsamples?\s*(?:blank\s*)?(?:\d+|before|after)?\s*$', tail):
            return 'Sample blank', None, '?', {}, 'Explicit acid-for-samples label'
        return 'Acid', None, '?', {}, 'Acid label; use verified sequence context'
    match = importers.STANDARD_LEVEL_RE.search(label)
    if match:
        try:
            level = importers.label_number(match.group(1))
        except ValueError:
            return 'Unresolved', None, '?', {}, f'Ambiguous prepared level "{match.group(1)}" in the label; enter the actual concentration.'
        scope, factors, evidence = importers.standard_scope(label, lib)
        return 'Standard', level, scope, factors, evidence
    if re.match(r'(?:qc|ccv|icv|ccb|icb|lcs)[\s_-]*\d*\b', low):          # "QC01", "CCV1": control solutions of a laboratory
        return 'Unresolved', None, '?', {}, 'QC-like label needs its actual identity/concentration'
    if re.search(r'\b(?:standard|std|qc|check|blank|control|crm|spike)\b|cms[-\s]*1|ss[-\s]*0\d{5}|ims[-\s]*104', low):
        return 'Unresolved', None, '?', {}, 'QC-like label needs its actual identity/concentration'
    return 'Sample', None, '?', {}, 'Unknown-sample label; verify mapping and bracketing'


def standard_family_key(label):
    """Label without its prepared level: groups 'MysteryMix 1 ppm' and 'MysteryMix 20 ppm'."""
    m = importers.STANDARD_LEVEL_RE.search(label)
    prefix = label[:m.start()] if m else label
    return normalized(prefix)


def equivalent_identity(first, second, lib=None):
    """True when two measurement names mean the same measurement (the same name written differently, or the
    same blank or acid blank with or without a number)."""
    lib = lib or library()
    if normalized(first) == normalized(second):
        return True
    if re.fullmatch(r'blank\s*\d+', normalized(first)):
        return re.sub(r'\s+', '', normalized(first)) == re.sub(r'\s+', '', normalized(second))

    def acid_key(text):
        value = normalized(text)
        if not re.match(r'^(?:hno\s*3|hcl\b)', value):
            return None
        value = re.sub(r'\s+(?:std\.?|standards?|samples?)\s*\d+\s*$', '', value)
        return re.sub(r'\s+', '', value)
    akey, bkey = acid_key(first), acid_key(second)
    if akey and akey == bkey:
        abase = re.sub(r'\s+', '', normalized(first)) == akey
        bbase = re.sub(r'\s+', '', normalized(second)) == bkey
        if abase or bbase:
            return True
        if re.sub(r'\s+', '', normalized(first)) == re.sub(r'\s+', '', normalized(second)):
            return True
    a, b = classify_label(first, lib), classify_label(second, lib)
    return (a[0] == b[0] == 'Standard' and a[2] != '?'
            and a[1:4] == b[1:4])


def remember_override(project, assignment, reason=''):
    """Record the analyst's answer for one measurement (its role, name and standard composition) with the
    reason and time, so that it is applied again when the run is checked."""
    if not (reason or '').strip():
        reason = f'Answered in step 2: {where_measured(project.assignments, assignment.sequence)} is {assignment.role.lower()}.'
    if assignment.role not in core.ROLES:
        raise ValueError('Unknown measurement role.')
    if not assignment.sample_id.strip():
        raise ValueError('Sample identity cannot be empty.')
    if assignment.role == 'Standard':
        validate_standard(assignment)
    state = state_for(project)
    record = {k: copy.deepcopy(getattr(assignment, k)) for k in ROLE_FIELDS}
    record.update(reason=reason.strip(), confirmed_utc=core.utc_now())
    state['overrides'][str(assignment.sequence)] = record
    state['events'].append({'action': 'identify_measurement',
                            'sequence': assignment.sequence, 'decision': copy.deepcopy(record)})


def remember_group_standard(project, sequences, elements, multipliers, reason='', levels=None):
    """One answer for several measurements of the SAME unresolved standard label.

    Each measurement keeps its own prepared level (from its own label unless
    ``levels`` gives it explicitly) and its own before/after position. The
    whole group is validated before anything is recorded.
    """
    if not (reason or '').strip():
        reason = f'Answered in step 2: standard with {elements} (measurements {", ".join(str(x) for x in sequences)}).'
    drafts = []
    for seq in sequences:
        a = copy.deepcopy(project.assignments[seq])
        a.role = 'Standard'
        a.report = False
        level = (levels or {}).get(seq)
        if level is None:
            m = importers.STANDARD_LEVEL_RE.search(a.sample_id)
            if not m:
                raise ValueError(f'Sequence {seq}: the label gives no prepared level; enter it for this measurement.')
            level = importers.label_number(m.group(1))
        a.standard_level = level
        a.standard_element = elements
        a.standard_multipliers = dict(multipliers)
        a.scope_source = 'Analyst-confirmed composition (grouped answer)'
        validate_standard(a)
        drafts.append(a)
    for a in drafts:
        project.assignments[a.sequence] = a
        remember_override(project, a, reason)


def keep_legacy_assignments(project):
    """Keep all roles of a project saved by an older version as the analyst's answers."""
    state = state_for(project)
    for assignment in project.assignments.values():
        remember_override(project, assignment, 'Analyst retained assignments from an older saved project.')
    state['legacy_pending'] = False


def method_token(project):
    """Checksum of the method recognition and wavelength settings, used to know whether an acknowledgement
    still applies."""
    # Same formula as the development builds so their saved acknowledgements stay valid.
    return digest({'recognition': project.method_recognition, 'method': project.settings.method,
                   'channels': {ch: asdict(cfg) for ch, cfg in project.channels.items()}})


def acknowledge_method(project, reason='Method discrepancies reviewed.'):
    """Record that the analyst reviewed the differences between the method table and the measured wavelengths."""
    state = state_for(project)
    state['method_acknowledgement'] = method_token(project)
    event = {'action': 'method_settings_reviewed', 'time': core.utc_now(),
             'method': project.settings.method, 'reason': reason,
             'unmatched_channels': (project.method_recognition or {}).get('unmatched_channels', [])}
    state['events'].append(event)
    project.decision_log.append(dict(event))


def method_record(project):
    """The library record of the method in use (None for an imported table)."""
    rec = project.method_recognition or {}
    for m in library().get('methods', []):
        if m.get('label') == project.settings.method and (not rec.get('sha256') or m.get('sha256') == rec.get('sha256')):
            return m
    return None


def _undefined(cfg):
    return cfg.preference_order is None and cfg.dl_mg_l is None and cfg.dl_mg_kg is None


def _wavelength_of(channel):
    parts = channel.split()
    try:
        return float(parts[1])
    except (IndexError, ValueError):
        return None


def view_columns(project):
    """Columns of the method's limits file that do not say axial or radial, for a
    wavelength measured in this session. Returns a list of dicts with the column,
    a stable key, the measured channels without a limit, and any recorded answer."""
    m = method_record(project)
    if not m:
        return []
    answers = state_for(project).get('view_answers', {})
    out = []
    for col in m.get('unresolved_columns', []):
        wl = float(col['wavelength'])
        measured = sorted(ch for ch in project.channels if ch.split()[0] == col['element']
                          and _wavelength_of(ch) is not None and abs(_wavelength_of(ch) - wl) < 0.0015)
        if not measured:
            continue
        key = f"{m.get('sha256', '')}|{col['element']} {col['wavelength']}"
        open_channels = [ch for ch in measured if _undefined(project.channels[ch])]
        out.append({'column': col, 'key': key, 'measured': measured, 'open': open_channels,
                    'answer': (answers.get(key) or {}).get('answer')})
    return out


def _apply_view(project, item, answer):
    col = item['column']
    target = f"{col['element']} {col['wavelength']} {answer}"
    if answer in ('axial', 'radial') and target in project.channels and _undefined(project.channels[target]):
        cfg = project.channels[target]
        cfg.preference_order = col['preference_order']
        cfg.dl_mg_l = col['dl_mg_l']
        cfg.dl_mg_kg = col['dl_mg_kg']
        cfg.limit_kind = col['limit_kind']
        cfg.limit_source = col['limit_source'] + f' (column without axial/radial; analyst answered {answer})'
        cfg.limit_source_sha256 = col['limit_source_sha256']
        return target
    return None


def answer_view_column(project, key, answer, reason='Answered in the questions list.'):
    """Record whether a limits-file column without axial/radial is axial or radial
    ('unknown' = do not use it). Only the analyst's answer is used; nothing is guessed."""
    if answer not in ('axial', 'radial', 'unknown'):
        raise ValueError('Answer must be axial, radial or unknown.')
    item = next((i for i in view_columns(project) if i['key'] == key), None)
    if item is None:
        raise ValueError('This question no longer applies.')
    state = state_for(project)
    acknowledged = bool(state.get('method_acknowledgement')) and state['method_acknowledgement'] == method_token(project)
    state.setdefault('view_answers', {})[key] = {'answer': answer, 'time': core.utc_now(), 'reason': reason}
    used = _apply_view(project, item, answer)
    col = item['column']
    name = f"{col['element']} {col['source_label']}"
    if used:
        note = (f'Method limits file column "{name}" has no axial/radial label. The analyst answered {answer}; '
                f'its {col["limit_kind"]} {col["dl_mg_l"]} mg/L / {col["dl_mg_kg"]} mg/kg ({col["limit_source"]}) is used for {used}.')
    else:
        note = (f'Method limits file column "{name}" has no axial/radial label. The analyst answered '
                f'{"do not know" if answer == "unknown" else answer}; the column is not used.')
    project.method_notes = [n for n in project.method_notes if not n.startswith(f'Method limits file column "{name}"')] + [note]
    if acknowledged:
        # The method itself was already confirmed; adding its own limit does not change that.
        state['method_acknowledgement'] = method_token(project)
    event = {'action': 'method_column_view_answered', 'time': core.utc_now(), 'method': project.settings.method,
             'column': name, 'answer': answer, 'applied_to': used or '', 'reason': reason}
    state['events'].append(event)
    project.decision_log.append(dict(event))
    return used


def _reapply_view_answers(project):
    """Keep recorded answers in force after the method table is applied again."""
    state = state_for(project)
    acknowledged = bool(state.get('method_acknowledgement')) and state['method_acknowledgement'] == method_token(project)
    changed = False
    for item in view_columns(project):
        if item['answer'] in ('axial', 'radial') and _apply_view(project, item, item['answer']):
            changed = True
    if changed and acknowledged:
        state['method_acknowledgement'] = method_token(project)


def _view_question(project, item):
    col = item['column']
    el, wl = col['element'], col['wavelength']
    label = project.settings.method
    name = f'{el} {col["source_label"]}'
    measured = wording.names(item['open']) if item['open'] else 'the measured wavelength'
    lines = [f'Does the limit of {name} belong to axial or radial?',
             f'The table of the method "{label}" gives {col["dl_mg_l"]:g} mg/L for {name}, but it does not say axial or radial. '
             f'This session contains {measured}, without another limit.',
             'Plasmatti uses the limit only for the direction that you choose. If you do not know it, the limit is not used.']
    return '\n'.join(lines)


def source_problems(project):
    """Discrepancies between the measurements and an AVG+STDEV workbook of the same run, from the structured
    comparison. A replicate PDF is never compared with the CSV: the CSV is the measurement source, so nothing
    depends on the PDF (comparisons saved by earlier versions are ignored)."""
    problems = []
    comp = project.source_comparison or {}
    for item in comp.get('comparisons', []):
        if item.get('ignored') or item.get('kind') != 'summary':
            continue  # an unrelated optional summary is reported in the notes; a PDF comparison no longer counts
        if item.get('failed'):
            problems.append(f'Summary cross-check FAILED for {item.get("secondary", "summary")}: {item["failed"]}')
            continue
        for cat, n in item.get('counts', {}).items():
            if n:
                problems.append(f'{item.get("secondary", "summary")}: {cat.replace("_", " ")} discrepancies: {n}')
                problems.extend('    ' + d for d in item.get('details', {}).get(cat, [])[:3])
    return problems


def blocks_token(project):
    """Identifies the blocks of samples as they are now; an answer is valid only for these blocks."""
    return digest([[b['before'], b['after'], b['samples']] for b in sample_blocks(project.assignments)])


def acknowledge_blocks(project, token, reason='Blocks of samples checked.'):
    """The analyst confirmed the blocks of samples Plasmatti found (asked whenever there is more than one)."""
    state = state_for(project)
    state['blocks_acknowledgement'] = token
    event = {'action': 'sample_blocks_confirmed', 'time': core.utc_now(), 'token': token, 'reason': reason}
    state['events'].append(event)
    project.decision_log.append(dict(event))


def design_token(project, key):
    """Identifies the design of the run as it is now (the type of every solution); an answer is valid only for it."""
    return digest([key] + [[a.sequence, a.role, a.standard_level if a.role == 'Standard' else None,
                            a.standard_element if a.role == 'Standard' else '']
                           for a in sorted(project.assignments.values(), key=lambda a: a.sequence)])


def acknowledge_design(project, key, token, reason='Confirmed by the user.'):
    """The analyst confirmed an unusual design of the run (one sample blank, standards on one side, an element without
    a standard)."""
    state = state_for(project)
    state.setdefault('design_acknowledgements', {})[key] = token
    event = {'action': 'run_design_confirmed', 'time': core.utc_now(), 'key': key, 'token': token, 'reason': reason}
    state['events'].append(event)
    project.decision_log.append(dict(event))


def block_rows(project, blocks):
    """The table of the question about blocks: [block, blank before, samples, blank after]."""
    a = project.assignments
    rows = []
    for i, b in enumerate(blocks, 1):
        names = [a[q].sample_id for q in b['samples']]
        what = names[0] if len(names) == 1 else f'{names[0]} to {names[-1]}'
        rows.append([str(i), f'{a[b["before"]].sample_id} (measurement {b["before"]})',
                     f'{what} ({len(names)} sample{"" if len(names) == 1 else "s"})',
                     f'{a[b["after"]].sample_id} (measurement {b["after"]})'])
    return rows


def _blocks_question(project, blocks):
    return (f'Were the samples measured in {len(blocks)} blocks?\n'
            'A block is a group of samples between two sample blanks. Plasmatti corrects each block with its own two blanks.\n'
            + '\n'.join(f'Block {n}: {before}, {what}, {after}' for n, before, what, after in block_rows(project, blocks)) +
            '\nIf one of these blanks is something else, for example a rinse, click No and change it.')


def acknowledge_source(project, token, reason='Main measurement file kept; discrepancy reviewed.'):
    """Record that the analyst reviewed a difference between two sources of the same run (the result is then
    marked as for review only)."""
    state = state_for(project)
    state['source_acknowledgement'] = token
    event = {'action': 'source_discrepancy_acknowledged', 'time': core.utc_now(), 'token': token, 'reason': reason}
    state['events'].append(event)
    project.decision_log.append(dict(event))


# A blank is asked about when it has no value on more than half of the wavelengths that the other blanks have
# ("failed"), or when it is far from them ("different") on more than half of the wavelengths of an element: more than
# ODD_BLANK_SPREAD times the difference between the blanks that agree (or the SD of the blanks, when it is larger), and more
# than ODD_BLANK_SHARE of the samples measured next to it (and more than the limit, when there is one).
ODD_BLANK_SPREAD = 5.0
ODD_BLANK_SHARE = 0.10
ODD_BLANK_MINIMUM = 3          # with two blanks, nobody can say which one is wrong


def unusual_blanks(project):
    """The blanks that failed or are very different from the other blanks of the same kind, in the order of the run:
    [{'sequence', 'kind' ('failed' or 'different'), 'missing', 'of', 'elements': {element: (value, the others)}}]."""
    book = {(r.sequence, r.channel): r for r in project.readings}
    channels = [c for c, setting in project.channels.items() if setting.enabled]
    samples = sorted(a.sequence for a in project.assignments.values() if a.role == 'Sample')
    found = {}

    def usable(sequence, channel):
        reading = book.get((sequence, channel))
        return reading if core._has_value(reading) else None

    for kinds in (('Sample blank', 'Both blanks'), ('Standard blank', 'Both blanks')):
        blanks = sorted(a.sequence for a in project.assignments.values() if a.role in kinds)
        good = []
        for b in blanks:
            others = [x for x in blanks if x != b]
            expected = [c for c in channels if others and 2 * sum(usable(x, c) is not None for x in others) >= len(others)]
            missing = [c for c in expected if usable(b, c) is None]
            if expected and 2 * len(missing) > len(expected):
                found.setdefault(b, {'sequence': b, 'kind': 'failed', 'missing': len(missing), 'of': len(expected),
                                     'elements': {}})
            else:
                good.append(b)
        by_element = defaultdict(list)
        for c in channels:
            by_element[core.split_channel(c)[0]].append(c)
        for element, lines in by_element.items():
            hits, counted = defaultdict(list), 0
            for c in lines:
                readings = {b: r for b, r in ((b, usable(b, c)) for b in good) if r is not None}
                if len(readings) < ODD_BLANK_MINIMUM:
                    continue
                counted += 1
                for b, value, others in _odd_values(project, readings, good, samples, book, c):
                    hits[b].append((value, others, c))
            for b, values in hits.items():
                if 2 * len(values) > counted:
                    value, others, _ = max(values, key=lambda x: abs(x[0] - x[1]))
                    entry = found.setdefault(b, {'sequence': b, 'kind': 'different', 'missing': 0, 'of': 0, 'elements': {}})
                    if entry['kind'] == 'different':
                        entry['elements'][element] = (value, others)
    return [found[b] for b in sorted(found)]


def _odd_values(project, readings, blanks, samples, book, channel):
    """The blanks that are far from the others on one wavelength: [(sequence, value, median of the others)]. More than
    half of the blanks must agree: the difference between them is what is normal, so two unusual blanks do not hide
    each other."""
    limit = project.channels[channel].dl_mg_l
    values = {b: r.raw_mean for b, r in readings.items()}
    middle = median(values.values())
    apart = sorted(abs(v - middle) for v in values.values())
    normal = max([apart[len(apart) // 2]] + [r.raw_sd or 0.0 for r in readings.values()])
    far = [b for b, v in values.items() if abs(v - middle) > ODD_BLANK_SPREAD * normal]
    if not far:
        return []
    others = median(v for b, v in values.items() if b not in far)
    out = []
    for b in far:
        away = abs(values[b] - others)
        place = blanks.index(b)
        low = blanks[place - 1] if place else -math.inf
        high = blanks[place + 1] if place + 1 < len(blanks) else math.inf
        near = [abs(book[(s, channel)].raw_mean - others) for s in samples
                if low < s < high and core._has_value(book.get((s, channel)))]
        if near and away > ODD_BLANK_SHARE * median(near) and (limit is None or away > limit):
            out.append((b, values[b], others))
    return out


def _blank_question(project, blank):
    """The question about one unusual blank, with the numbers that show why it is asked."""
    a = project.assignments[blank['sequence']]
    unit = 'mg/kg' if project.settings.sample_type == core.SOLID_CALIBRATED else 'mg/L'
    place = f'measurement {a.sequence}' + (f', tray position {a.position}' if a.position is not None else '')
    head = f'Is the blank "{a.sample_id}" correct? ({place})\n'
    if blank['kind'] == 'failed':
        return (head + f'The file has no value for this blank at {blank["missing"]} of {blank["of"]} wavelengths, so the '
                'measurement probably failed.\nIf you leave it out, Plasmatti uses the other blanks.')
    elements = blank['elements']
    first = max(elements, key=lambda e: abs(elements[e][0] - elements[e][1]) / (abs(elements[e][1]) or 1e-12))
    value, others = elements[first]
    numbers = f'{value:.3g} {unit} {first}, and the others have about {others:.3g} {unit}'
    names = wording.names(sorted(elements)[:6] + ([f'{len(elements) - 6} more'] if len(elements) > 6 else []))
    if len(elements) == 1:
        text = f'It has much {"more" if value > others else "less"} {first} than the other blanks. It has {numbers}.'
    else:
        text = f'It is very different from the other blanks for {names}. For example, it has {numbers}.'
    return head + text + ('\nPlasmatti subtracts this blank from the solutions measured near it. If you leave it out, '
                          'Plasmatti uses the other blanks.')


def blank_token(project, blank):
    """Identifies the reason for the question; an answer is valid only for it."""
    a = project.assignments[blank['sequence']]
    return digest([a.sequence, a.role, blank['kind'], sorted(blank['elements'])])


def answer_blank(project, sequence, token, use, reason=''):
    """The analyst uses an unusual blank as it is, or leaves it out (its type becomes "Do not use")."""
    a = project.assignments[sequence]
    if use:
        state = state_for(project)
        state.setdefault('design_acknowledgements', {})[f'blank:{sequence}'] = token
        event = {'action': 'unusual_blank_used', 'time': core.utc_now(), 'sequence': sequence, 'token': token,
                 'reason': reason or 'The blank is correct.'}
        state['events'].append(event)
        project.decision_log.append(dict(event))
        return
    a.role, a.report = 'Ignore', False
    a.scope_source = 'Analyst left out this blank'
    remember_override(project, a, reason or 'This blank failed or is very different from the other blanks, so it is not used.')


def _is_synthetic_fixture(project):
    return project.demo and any(Path(p).name == 'Plasmatti_SIMULATED_demo.csv' for p in project.source_paths)


def identify(project, lib=None, state=None):
    """Assign roles from labels + sequence context; return unresolved items.

    Recorded analyst decisions (bound to these imported records) take
    precedence. Preparation fields, report names and inclusion choices are not
    touched. Returns {sequence: reason} for measurements needing an answer.
    """
    lib = lib or library()
    state = state if state is not None else state_for(project)
    groups = grouped_readings(project)
    unresolved, acids = {}, set()
    synthetic = _is_synthetic_fixture(project)
    exported = (project.source_comparison or {}).get('export_standards') or {}
    saved = state.get('saved_standards') or {}
    for sequence, assignment in project.assignments.items():
        if sequence not in groups:
            continue
        previous = assignment.role
        override = state['overrides'].get(str(sequence))
        if override:
            for fld in ROLE_FIELDS:
                setattr(assignment, fld, copy.deepcopy(override[fld]))
        elif str(sequence) in exported:
            # The export gives this solution's standard concentrations: a standard of exactly these elements (the
            # level is 1 mg/L and each element's concentration is its multiplier).
            nominal = exported[str(sequence)]
            assignment.sample_id = groups[sequence][0].sample_id
            assignment.role = 'Standard'
            assignment.standard_level = 1.0
            assignment.standard_element = '+'.join(sorted(nominal))
            assignment.standard_multipliers = {e: float(v) for e, v in nominal.items()}
            assignment.scope_source = 'Standard concentrations given in the instrument export'
        else:
            reading = groups[sequence][0]
            assignment.sample_id = reading.sample_id
            kind, level, scope, factors, evidence = classify_label(reading.sample_id, lib)
            if core.DRIFT_NAME_RE.match(reading.sample_id) and not (kind == 'Standard' and scope not in ('', '?')):
                kind, level, scope, factors = 'Drift solution', 1.0, '', {}
                evidence = 'Named as a drift solution (a solution measured again through the run to follow the drift)'
            elif core.DRIFT_WORD_RE.match(reading.sample_id) and kind == 'Sample':
                kind, evidence = 'Unresolved', 'QC-like label: the name starts with "drift"'
            kept = saved.get(str(sequence))
            if kept and kept['sample_id'] == reading.sample_id and kind in ('Standard', 'Unresolved'):
                # an opened project keeps the concentrations it was calculated with, also when the library changed
                kind, level, scope = 'Standard', kept['standard_level'], kept['standard_element']
                factors, evidence = kept['standard_multipliers'], kept['scope_source']
            if exported and kind == 'Standard':
                # The export names its standards; a solution it does not name is not taken for one from its name
                # (for example a carrier solution called "CARRIERS 40200 ppm").
                kind, evidence = 'Unresolved', ('Its name looks like a standard, but the instrument export gives no '
                                                'standard concentrations for it.')
            if kind == 'Standard' and scope == '?' and synthetic and reading.sample_id.startswith('Multi '):
                # Old automated unit tests use a visibly fictional 'Multi'
                # solution. Only that named fixture gets an explicit wildcard;
                # real data (including the anonymized demo) never invents scope.
                scope, evidence = '*', 'Explicit all-element synthetic test fixture (not for laboratory data)'
            if kind == 'Unresolved':
                unresolved[sequence] = evidence
                assignment.role = 'Ignore'   # never silently report an unidentified QC measurement
            else:
                assignment.role = 'Ignore' if kind == 'Acid' else kind
            assignment.standard_level = level
            assignment.standard_element = scope
            assignment.standard_multipliers = dict(factors)
            assignment.scope_source = evidence
            if kind == 'Acid':
                acids.add(sequence)
            if kind == 'Standard' and scope == '?':
                unresolved[sequence] = evidence
        if assignment.role != 'Sample':
            assignment.report = False
        elif previous != 'Sample':
            assignment.report = True
        if assignment.role == 'Sample' and not assignment.report_name:
            assignment.report_name = assignment.sample_id
    _standards_summary(project, unresolved)
    if any(not k.startswith('Unrecognized standard') and 'documented standard group' not in k
           for k in unresolved.values()):
        return unresolved
    samples = sorted(a.sequence for a in project.assignments.values() if a.role == 'Sample')
    if not samples:
        return unresolved
    first, last = samples[0], samples[-1]
    _acid_sample_blanks(project, acids, first, last, state)
    _final_acid_after_standards(project, last, state)
    sample_blanks = sorted(a.sequence for a in project.assignments.values()
                           if a.role in ('Sample blank', 'Both blanks'))
    for side in ('before', 'after'):
        stds = sorted(a.sequence for a in project.assignments.values() if a.role == 'Standard'
                      and (a.sequence < first if side == 'before' else a.sequence > last))
        if not stds:
            continue
        start, end = stds[0], stds[-1]
        explicit = [a.sequence for a in project.assignments.values()
                    if a.role in ('Standard blank', 'Both blanks') and a.sequence < start
                    and (a.sequence < first if side == 'before' else a.sequence > last)]
        potential = [s for s in acids if s < start
                     and project.assignments[s].role not in ('Sample blank', 'Both blanks')
                     and (s < first if side == 'before' else s > last)]
        if not explicit and len(potential) == 1:
            a = project.assignments[potential[0]]
            a.role = 'Standard blank'
            a.scope_source = 'Unique acid preceding the ' + side + ' standard region'
        elif potential:
            for sequence in potential:
                unresolved[sequence] = 'Is this the blank of the standards?\nThere is more than one acid solution before the standards. One of them is the blank of the standards, and the others are rinses.\nChoose "Standard blank" for the right one and "Do not use" for a rinse.'
        for sequence in acids:
            a = project.assignments[sequence]
            if a.role in ('Standard blank', 'Sample blank', 'Both blanks') or sequence in unresolved:
                continue
            if not (sequence < first if side == 'before' else sequence > last):
                continue
            cleanup = (sequence > end and
                       (side == 'after' or any(sequence < b < first for b in sample_blanks)))
            if cleanup:
                a.scope_source = 'Cleanup acid after the ' + side + ' standard region'
            else:
                unresolved[sequence] = 'Is this acid solution a blank or a rinse?\nIts place in the session does not show what it was used for.\nChoose its type. For a rinse, choose "Do not use".'
    _blanks_before_standard_groups(project, state)
    blocks = sample_blocks(project.assignments)
    for sequence in acids:
        if first <= sequence <= last and str(sequence) not in state['overrides']:
            a = project.assignments[sequence]
            if a.role == 'Ignore' and a.scope_source.startswith(RINSE_SOURCE):
                continue
            if (a.role not in ('Sample blank', 'Both blanks', 'Standard blank') and len(blocks) > 1
                    and not any(b['before'] < sequence < b['after'] for b in blocks)):
                a.role = 'Ignore'
                a.scope_source = BETWEEN_BLOCKS_SOURCE
                continue
            unresolved[sequence] = 'Is this acid solution a blank or a rinse?\nIt was measured between the samples.\nChoose its type. For a rinse, choose "Do not use".'
    return unresolved


def _blanks_before_standard_groups(project, state):
    """Runs often measure one blank, then the standards, then the samples, and repeat
    this (for example every 25 samples). The blank just before a group of standards then serves both the standards
    and the samples next to it. Used only where a group of standards has no standard blank of its own; an answer
    already given wins."""
    order = sorted(project.assignments.values(), key=lambda a: a.sequence)
    groups, current = [], []
    for a in order:
        if a.role == 'Standard':
            current.append(a.sequence)
        elif a.role in ('Sample', ) and current:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    for group in groups:
        start = group[0]
        before = [a for a in order if a.sequence < start]
        own = None
        for a in reversed(before):
            if a.role in ('Standard blank', 'Both blanks'):
                own = a
                break
            if a.role in ('Sample', 'Standard'):
                break
        if own is not None:
            continue
        for a in reversed(before):
            if a.role in ('Sample', 'Standard'):
                break
            if a.role == 'Sample blank' and str(a.sequence) not in state['overrides']:
                a.role = 'Both blanks'
                a.scope_source = SHARED_BLANK_SOURCE + ' (and next to the samples): it serves both the standards and the samples'
                break


SHARED_BLANK_SOURCE = 'The blank just before these standards'
RINSE_SOURCE = 'Rinse between the samples'
BETWEEN_BLOCKS_SOURCE = ('Acid between two blocks of samples: not used (each block is corrected with the sample '
                         'blanks just before and just after it)')


def _method_summary(method, rec, lib_):
    """The method for the identification summary: its name (or that the file names give none) and where the
    preference order and the limits come from."""
    if rec.get('status') == 'MASTER':
        name = 'not named in the file names' if not method or method in (core.MASTER_NAME, core.NO_LIMIT_TABLE, core.OWN_TABLE_NAME) else method
        return f'{name} (preference order and limits: {(rec.get("source") or core.MASTER_NAME).lower()})'
    name = methods.describe_method(method, lib_) if method else 'not identified'
    return f'{name} ({rec.get("status", "UNRESOLVED").replace("_", " ").lower()})'


def where_measured(assignments, sequence) -> str:
    """How a measurement is named in messages: the instrument's sequence number and the autosampler position,
    which is on the autosampler sheet ("measurement 15, position 43")."""
    a = assignments.get(sequence) if hasattr(assignments, 'get') else None
    pos = getattr(a, 'position', None)
    return f'measurement {sequence}, position {pos}' if pos is not None else f'measurement {sequence}'


def sample_blocks(assignments):
    """The blocks of samples of a session, in order: the samples between a sample blank and the next sample
    blank. Each block is corrected with these two blanks, the blanks measured immediately before and after its
    samples, which are closest to them in time. A rinse or a check solution inside a block does not
    split it. Returns [{'before': seq, 'after': seq, 'samples': [seq, seq]}]."""
    blanks = sorted(a.sequence for a in assignments.values() if a.role in ('Sample blank', 'Both blanks'))
    samples = sorted(a.sequence for a in assignments.values() if a.role == 'Sample')
    out = []
    for b0, b1 in zip(blanks, blanks[1:]):
        inside = [s for s in samples if b0 < s < b1]
        if inside:
            out.append({'before': b0, 'after': b1, 'samples': inside})
    return out


def _final_acid_after_standards(project, last, state):
    """An acid named as a sample blank at the very end, after the standards that follow the
    samples, is not used when a blank already stands between the last sample and those
    standards (e.g. "HNO3 1.5% samples std" just after the samples). The blank closest to the
    samples is the sample blank; the last acid of the session is not used."""
    stds = [a.sequence for a in project.assignments.values() if a.role == 'Standard' and a.sequence > last]
    if not stds:
        return
    inner = [a for a in project.assignments.values() if a.role in ('Sample blank', 'Both blanks')
             and last < a.sequence < min(stds)]
    outer = [a for a in project.assignments.values() if a.role == 'Sample blank' and a.sequence > max(stds)
             and str(a.sequence) not in state['overrides']]
    if len(inner) == 1 and outer:
        for a in outer:
            a.role = 'Ignore'
            a.scope_source = (f'Last acid of the session, after the standards: not used (the blank after the samples '
                              f'is {where_measured(project.assignments, inner[0].sequence)})')


def _acid_sample_blanks(project, acids, first, last, state):
    """When no measurement is labeled as a blank:
    the sample blank is the acid (HNO3 1.5 %) measured just before the first sample and the
    acid measured just after the last sample. The acid after the samples also serves as the
    standard blank of the standards that follow it. An acid between the samples is a rinse
    after very high samples and is not used in the calculation.
    Applied only when no measurement is labeled or answered as a sample blank, and only
    when exactly one acid stands in each gap; anything else is still asked."""
    roles = {a.sequence: a.role for a in project.assignments.values()}
    if any(r in ('Sample blank', 'Both blanks') for r in roles.values()):
        return
    free = [s for s in acids if str(s) not in state['overrides']]
    others = [s for s, r in roles.items() if r != 'Ignore' and s not in acids]
    before_others = [s for s in others if s < first]
    after_others = [s for s in others if s > last]
    gap_before = [s for s in acids if s < first and (not before_others or s > max(before_others))]
    gap_after = [s for s in acids if s > last and (not after_others or s < min(after_others))]
    if len(gap_before) != 1 or len(gap_after) != 1 or gap_before[0] not in free or gap_after[0] not in free:
        return
    a = project.assignments[gap_before[0]]
    a.role, a.scope_source = 'Sample blank', 'Acid just before the first sample: the sample blank (no measurement is labeled as a blank)'
    a = project.assignments[gap_after[0]]
    if after_others:
        a.role = 'Both blanks'
        a.scope_source = 'Acid just after the last sample: the sample blank, and the standard blank of the standards after it'
    else:
        a.role, a.scope_source = 'Sample blank', 'Acid just after the last sample: the sample blank (no measurement is labeled as a blank)'
    for s in free:
        if first < s < last:
            a = project.assignments[s]
            a.role, a.scope_source = 'Ignore', RINSE_SOURCE + ' (cleaning after high samples; not used in the calculation)'


def keep_saved_standards(project):
    """For a project that is opened: its standards keep the concentrations that are saved in it, although the method library
    can hold others now. Returns the names of the standards for which the library is different."""
    state, lib, saved, changed = state_for(project), library(), {}, []
    for a in project.assignments.values():
        if a.role != 'Standard' or a.standard_element in ('', '?') or a.standard_level is None:
            continue
        saved[str(a.sequence)] = {k: copy.deepcopy(getattr(a, k)) for k in
                                  ('sample_id', 'standard_level', 'standard_element', 'standard_multipliers', 'scope_source')}
        if str(a.sequence) in state['overrides'] or 'export' in (a.scope_source or ''):
            continue
        kind, level, scope, factors, _ = classify_label(a.sample_id, lib)
        if kind != 'Standard' or scope == '?' or a.sample_id in changed:
            continue
        now = core.Assignment(a.sequence, a.position, a.sample_id, 'Standard', level, scope, standard_multipliers=dict(factors))
        if set(core.standard_contents(now).split(', ')) != set(core.standard_contents(a).split(', ')):
            changed.append(a.sample_id)
    state['saved_standards'] = saved
    return changed


def _standards_summary(project, unresolved):
    details = [{'sequence': a.sequence, 'standard': a.sample_id,
                'elements': a.standard_element, 'source': a.scope_source}
               for a in sorted(project.assignments.values(), key=lambda x: x.sequence) if a.role == 'Standard']
    bad = sum(d['sequence'] in unresolved for d in details)
    project.standards_recognition = {'recognized': len(details) - bad, 'unresolved': bad, 'details': details,
                                     'status': 'MATCHED' if details and not bad else 'REVIEW'}


def _plain_row(text):
    """The question (first line) and its explanation for a solution that Plasmatti could not recognize."""
    if text.startswith(('Unrecognized standard', 'QC-like label')):
        return ('What is this solution?\n'
                'The name looks like a standard or a control solution, but the file does not say what it contains.\n'
                'Choose what it is. If it is a standard, enter its elements and concentrations.')
    if text.startswith('Its name looks like a standard'):
        return ('What is this solution?\n'
                'The name looks like a standard, but the file gives no concentrations for it.\n'
                'Choose what it is. If it is a standard, enter its elements and concentrations.')
    if 'documented standard group' in text:
        names = text.split(':', 1)[-1].strip()
        return ('Which standard is this?\n'
                f'The name fits more than one of your saved standards: {names}.\n'
                'Choose the right one.')
    if text.startswith('Ambiguous prepared level'):
        return ('What is the concentration of this standard?\n'
                'The name does not show it clearly.\n'
                'Enter the concentration of each element.')
    return text


def how_recognized(project, a):
    """How Plasmatti knows what a solution is, in a few words for the list of all measurements."""
    source = a.scope_source or ''
    if str(a.sequence) in (state_for(project).get('overrides') or {}) or source.startswith('Analyst'):
        return 'You chose it'
    if source.startswith('Standard concentrations given'):
        return 'The file gives its concentrations'
    if source.startswith(('Unique acid', 'Cleanup acid', 'Acid just', 'Last acid', 'The blank just', RINSE_SOURCE, BETWEEN_BLOCKS_SOURCE)):
        return 'By its place in the session'
    if a.role == 'Sample':
        return 'It has no blank or standard name'
    return 'By its name' if a.role in core.ROLES else 'Not recognized'


def question_with_name(project, sequence, text):
    """'What is this solution?' with the name and the place of the solution: 'What is "Std 1"? (measurement 2, tray
    position 2)'."""
    head, _, rest = text.partition('\n')
    a = project.assignments[sequence]
    place = f'measurement {sequence}' + (f', tray position {a.position}' if a.position is not None else '')
    name = f'"{a.sample_id}"'
    for old in ('this solution', 'this acid solution', 'this standard', 'this sample'):
        if old in head:
            head = head.replace(old, name if old != 'this standard' else f'the standard {name}', 1)
            break
    else:
        if head.startswith('Which standard is this'):
            head = f'Which standard is {name}?'
        elif head.startswith('Is this the blank'):
            head = f'Is {name} the blank of the standards?'
    return f'{head} ({place})' + ('\n' + rest if rest else '')


def _method_question(project, outcome):
    status = outcome.get('status', 'UNRESOLVED')
    label = project.settings.method or outcome.get('label', '')
    if status == 'REVIEW_APPLIED':
        missing = [ch for ch in project.channels if _undefined(project.channels[ch])]
        hints = outcome.get('hints') or []
        lines = [f'Was "{label}" the method used?',
                 f'Plasmatti found "{hints[0]}" in the names of your files.' if hints else
                 'The wavelengths of this session fit this method best.']
        if missing:
            lines.append(f'{wording.names(missing)} {"is" if len(missing) == 1 else "are"} not in this method, so '
                         f'{"it has" if len(missing) == 1 else "they have"} no limit. Plasmatti uses '
                         f'{"it" if len(missing) == 1 else "them"} only if the element has no other usable wavelength.')
        lines.append('If this is the wrong method, click No and choose another one.')
        return '\n'.join(lines)
    if status == 'REVIEW' and outcome.get('candidates'):
        cands = sorted(outcome['candidates'][:3], key=lambda c: (len(c.get('unmatched_measured_channels') or []), -c.get('jaccard', 0)))
        lines = '; '.join(f'{c["label"]} ({c["matched_channels"]} of {c["measured_channels"]} measured wavelengths)' for c in cands)
        return ('Which method was used?\n'
                'More than one method fits the wavelengths of this session.\n'
                f'The closest methods are {lines}.\n'
                'Choose the right method from the list.')
    if status in ('UNRESOLVED', 'REVIEW'):
        return ('Which method was used?\n'
                'None of the saved methods fits the wavelengths of this session.\n'
                'Choose the method from the list, or add your own table with limits.')
    return outcome.get('message') or 'Which method was used?\nChoose the method, or confirm it.'


def inspect_run(project):
    """Automatically identify then validate; return questions, never fake data."""
    state = state_for(project)
    lib = library()
    groups = grouped_readings(project)
    issues = []
    problems_src = []

    def add(kind, message, sequences=(), **extra):
        issue = {'kind': kind, 'message': message, 'sequences': sorted(set(sequences)),
                 'type': 'problem' if kind in ('input', 'structure') else 'question'}
        issue.update(extra)
        issue['id'] = digest({k: issue[k] for k in ('kind', 'message', 'sequences')})
        issues.append(issue)

    def finish():
        report = {'ready': not issues, 'issues': issues,
                  'counts': dict(Counter(a.role for a in project.assignments.values())),
                  'method': project.settings.method, 'method_token': method_token(project),
                  'source_token': digest(problems_src), 'review_only': bool(problems_src),
                  'blocks_token': blocks_token(project)}
        state['last_check'] = copy.deepcopy(report)
        return report
    if state.get('legacy_pending'):          # a project without recorded answers: its saved types are kept
        keep_legacy_assignments(project)
        state = state_for(project)
    if not groups:
        add('input', 'Plasmatti found no measurements in this file.\nGo back to Step 1 and choose the results file of one measurement session.')
    if set(groups) != set(project.assignments):
        add('input', 'The project and the measurement file do not belong together.\nGo back to Step 1 and open the project again, or add the right measurement file.')
    for sequence, records in groups.items():
        if len({(r.position, r.sample_id) for r in records}) != 1:
            add('input', f'Measurement {sequence} has two different names in your files.\nThe files probably come from two sessions.\nGo back to Step 1 and add only the files of one session.')
        if len({r.channel for r in records}) != len(records):
            add('input', f'Measurement {sequence} has the same wavelength twice.\nThis happens when two sessions were put together in one file.\nGo back to Step 1 and add the original file of one session.')
    if issues:
        return finish()
    unknown = identify(project, lib, state)
    row_problems = defaultdict(list)
    # Without any autosampler file, the instrument's own sample labels are the identity
    # (older exports); that is one stated fact about the run, not a question per sample.
    no_map_supplied = not any(r.mapped_sample_id for records in groups.values() for r in records)
    for sequence, assignment in project.assignments.items():
        if sequence in unknown:
            row_problems[sequence].append(_plain_row(unknown[sequence]))
        records = groups[sequence]
        reading = records[0]
        mapped = {r.mapped_sample_id for r in records if r.mapped_sample_id}
        confirmed = str(sequence) in state['overrides']
        if len(mapped) > 1:
            add('input', f'Measurement {sequence} has two different names in the autosampler file.\nPlasmatti cannot know which name is correct.\nCorrect the autosampler file, and add it again in Step 1.')
        elif not confirmed:
            if mapped and not equivalent_identity(reading.sample_id, next(iter(mapped)), lib):
                row_problems[sequence].append(f'Which name is correct, "{reading.sample_id}" or "{next(iter(mapped))}"?\nThe first name comes from the measurement file, and the second one from the autosampler file.\nChoose the correct name. Plasmatti shows it in the results.')
            elif not mapped and assignment.role == 'Sample' and not no_map_supplied:
                row_problems[sequence].append('What is the name of this sample?\nThis measurement is not in the autosampler file.\nCheck the name, or go back to Step 1 and add the right autosampler file.')
        if assignment.role not in core.ROLES:
            row_problems[sequence].append('What is this solution?\nPlasmatti cannot see from its name if it is a sample, a blank or a standard.\nChoose its type.')
        if assignment.role == 'Standard' and sequence not in unknown:
            try:
                validate_standard(assignment)
            except (ValueError, TypeError) as exc:
                row_problems[sequence].append(str(exc))
    # Group repeated consequences of ONE missing composition: same label family,
    # same single problem -> one question listing every affected measurement.
    grouped = defaultdict(list)
    singles = {}
    for sequence, messages in sorted(row_problems.items()):
        a = project.assignments[sequence]
        if (len(messages) == 1 and a.role == 'Standard' and a.standard_element == '?'
                and str(sequence) not in state['overrides']):
            grouped[standard_family_key(a.sample_id)].append(sequence)
        else:
            singles[sequence] = messages
    for family, seqs in sorted(grouped.items(), key=lambda kv: kv[1][0]):
        if len(seqs) == 1:
            singles[seqs[0]] = row_problems[seqs[0]]
            continue
        labels = sorted({project.assignments[s].sample_id for s in seqs})
        written = re.search(re.escape(family), labels[0], re.I)      # the name as the instrument file writes it
        counts = Counter(project.assignments[q].sample_id for q in seqs)
        what = [f'{name} ({n} time{"" if n == 1 else "s"})' for name, n in counts.items()]
        what = what[0] if len(what) == 1 else ', '.join(what[:-1]) + ' and ' + what[-1]
        add('standard_group', f'What does the standard "{written[0] if written else family}" contain?\n'
            'The file does not say which elements this standard contains.\n'
            f'It was measured {len(seqs)} times: {what}.\n'
            f'Enter the elements and their concentrations once. Plasmatti uses them for all {len(seqs)} measurements.', seqs)
    for sequence, messages in sorted(singles.items()):
        add('row', '\n'.join([question_with_name(project, sequence, messages[0])] + messages[1:]), [sequence])
    if not row_problems:
        assignments = list(project.assignments.values())
        drift_run = any(a.role == 'Drift solution' for a in assignments)
        samples = sorted(a.sequence for a in assignments if a.role == 'Sample')
        blanks = sorted(a.sequence for a in assignments if a.role in ('Sample blank', 'Both blanks'))
        accepted = state.get('design_acknowledgements') or {}

        def ask(key, message, sequences=()):
            """A question about the design of the run, until the analyst has confirmed it for these measurements."""
            token = design_token(project, key)
            if accepted.get(key) != token:
                add('design', message, sequences, key=key, token=token)
        if not samples:
            add('structure', 'There are no samples in this session.\nPlasmatti recognized every solution as a blank, a standard or a rinse.\nIf this is wrong, click "Change a measurement". Otherwise, go back to Step 1 and choose another file.', list(project.assignments))
        elif not blanks:
            add('structure', 'There is no sample blank.\nPlasmatti subtracts the sample blank from the samples, so it needs at least one.\nIf one of the solutions is the sample blank, click "Change a measurement". Otherwise, go back to Step 1 and add the complete session.',
                [a.sequence for a in assignments if a.role != 'Standard'])
        elif len(blanks) == 1:
            ask('one_blank', 'Plasmatti found only one sample blank. Is this correct?\nUsually there is one before and one after the samples. With one blank, Plasmatti subtracts the same value from every sample and cannot correct changes during the run.', blanks)
        else:
            outside = [s for s in samples if not (blanks[0] < s < blanks[-1])]
            if outside:
                names = ', '.join(project.assignments[q].sample_id for q in outside[:4]) + (f' and {len(outside) - 4} more' if len(outside) > 4 else '')
                ask('blank_one_side', 'Some samples have a sample blank on one side only. Is this correct?\n'
                    f'These samples are {names}. Plasmatti subtracts the nearest blank from them and cannot correct changes during the run.', outside)
        if samples:
            first, last = samples[0], samples[-1]
            # Standards between the samples (a run bracketed several times) split it into segments: each sample is
            # corrected with the standards nearest before and after it (CorrectionContext.for_sample). A run with
            # standards only before and after all the samples is one segment.
            inner = sorted(a.sequence for a in assignments if a.role == 'Standard' and first < a.sequence < last)
            segments, current = [], []
            for q in samples:
                if current and any(current[-1] < x < q for x in inner):
                    segments.append((current[0], current[-1]))
                    current = []
                current.append(q)
            segments.append((current[0], current[-1]))
            many = len(segments) > 1
            elements = {core.split_channel(ch)[0] for ch, cfg in project.channels.items() if cfg.enabled}
            standards_of_run = [a for a in assignments if a.role == 'Standard']
            one_side, incomplete = [], set()          # (side, first, last) without standards; elements with a level on one side
            shared = []                               # (side, blank) of standards without a blank of their own
            if not elements:
                add('method', 'All wavelengths are switched off.\nPlasmatti cannot calculate anything without a wavelength.\nClick "Wavelengths and limits" and switch on at least one wavelength.')
            elif not standards_of_run and not drift_run:
                add('structure', 'There are no standards in this session.\nPlasmatti needs at least one standard to correct the results.\nIf one of the solutions is a standard, click "Change a measurement". Otherwise, go back to Step 1 and add the complete session.',
                    [a.sequence for a in assignments if a.role != 'Sample'])
            for k, (sf, sl) in enumerate(segments if elements and standards_of_run else []):
                low_bound = segments[k - 1][1] if k else -math.inf          # the last sample of the segment before
                high_bound = segments[k + 1][0] if k + 1 < len(segments) else math.inf
                where = f' (measurements {sf} to {sl})' if many else ''
                group = {}
                for side in ('before', 'after'):
                    lo, hi = (low_bound, sf) if side == 'before' else (sl, high_bound)
                    standards = [a for a in assignments if a.role == 'Standard' and lo < a.sequence < hi]
                    group[side] = standards
                    if not standards:
                        one_side.append((side, sf, sl))
                        continue
                    start = min(a.sequence for a in standards)
                    candidates = [a for a in assignments if a.role in ('Standard blank', 'Both blanks')
                                  and lo < a.sequence < start]
                    earlier = [a for a in assignments if a.role in ('Standard blank', 'Both blanks', 'Sample blank')
                               and a.sequence < start]
                    if not candidates and earlier:        # the last blank before these standards serves them
                        shared.append((side, max(earlier, key=lambda a: a.sequence)))
                        candidates = earlier[-1:]
                    elif (len(candidates) == 1 and candidates[0].role == 'Both blanks' and len(blanks) > 1
                          and candidates[0].scope_source.startswith(SHARED_BLANK_SOURCE)):
                        shared.append((side, candidates[0]))          # a sample blank that Plasmatti uses for both
                    if len(candidates) != 1:
                        add('structure', f'Which solution is the blank of the standards {side} the samples{where}?\n'
                            + ('Plasmatti did not find a blank before these standards.' if not candidates else
                               'Plasmatti found more than one blank before these standards.')
                            + ' It subtracts this blank from the standards.\nClick "Change a measurement" and choose the type "Standard blank" for the right solution.',
                            [a.sequence for a in assignments if lo < a.sequence < start])
                    extras = [a.sequence for a in assignments if a.role in ('Standard blank', 'Both blanks')
                              and start < a.sequence < max(s_.sequence for s_ in standards)]
                    if extras:
                        add('structure', f'There are two groups of standards {side} the samples{where}.\nPlasmatti expects one group of standards before and one group after the samples.\nClick "Change a measurement" and choose "Do not use" for the group that you do not need.', extras)
                for element in elements:
                    before, after = (
                        {a.standard_level * a.standard_multipliers.get(element, 1.0) for a in group[side]
                         if core._scope_contains(a, element)} for side in ('before', 'after'))
                    if group['before'] and group['after'] and before != after:
                        incomplete.add(element)
            if standards_of_run and elements and not any(i['type'] == 'problem' for i in issues):
                missing = sorted(e for e in elements if not any(core._scope_contains(a, e) for a in standards_of_run))
                if len(missing) == len(elements) and not drift_run:
                    add('structure', 'The standards contain none of the measured elements.\nPlasmatti needs at least one standard of an element to calculate its results.\nCheck what the standards contain with "Change a measurement", or go back to Step 1 and add the complete session.',
                        [a.sequence for a in standards_of_run])
                elif missing and not drift_run:
                    names = missing[0] if len(missing) == 1 else ', '.join(missing[:-1]) + ' and ' + missing[-1]
                    ask('missing_standards:' + '+'.join(missing), f'There is no standard for {names}. Continue without '
                        f'{"it" if len(missing) == 1 else "them"}?\nPlasmatti cannot calculate {"this element" if len(missing) == 1 else "these elements"}. '
                        'All other elements are calculated.')
                if shared and len(blanks) > 1:
                    sides = {side for side, _ in shared}
                    where = 'standards' if many or len(sides) == 2 else f'standards {sides.pop()} the samples'
                    used = sorted({a.sample_id for _, a in shared})
                    ask('shared_blank', f'There is no separate blank for the {where}. Use the sample blank?\n'
                        f'Plasmatti subtracts "{used[0]}" from these standards'
                        + ('.' if len(used) == 1 else ', or the last blank that was measured before them.'), [a.sequence for _, a in shared])
                if one_side:
                    if len(segments) == 1:
                        other = 'before' if one_side[0][0] == 'after' else 'after'
                        head = f'The standards were measured only {other} the samples. Is this correct?'
                        tail = 'Usually they are measured before and after the samples.'
                    else:
                        head = 'Some samples have standards on one side only. Is this correct?'
                        tail = 'These are ' + ' and '.join(f'measurements {a} to {b}' if a != b else f'measurement {a}'
                                                           for a, b in sorted({(a, b) for _, a, b in one_side})) + '.'
                    ask('standards_one_side', f'{head}\n{tail} With standards on one side, Plasmatti cannot correct changes during the run.')
                elif incomplete:
                    names = sorted(incomplete)
                    names = names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]
                    ask('level_one_side', f'Not all standards of {names} were measured before and after the samples. Is this correct?\n'
                        'A standard that was measured only once is used with this value, so changes during the run cannot be corrected with it.')
    _reapply_view_answers(project)
    outcome = project.method_recognition or {}
    method_ok = bool(project.settings.method) and (
        outcome.get('status') in ('MATCHED', 'MANUAL_SELECTED', 'MASTER') or
        (outcome.get('status') == 'REVIEW_APPLIED' and
         state['method_acknowledgement'] == method_token(project)))
    if not method_ok:
        add('method', _method_question(project, outcome), status=outcome.get('status', 'UNRESOLVED'))
    for item in view_columns(project):
        if item['answer'] is None and item['open']:
            add('method_view', _view_question(project, item), key=item['key'])
    if not row_problems and not any(i['type'] == 'problem' for i in issues):
        used = state.get('design_acknowledgements') or {}
        for blank in unusual_blanks(project):
            token = blank_token(project, blank)
            if used.get(f'blank:{blank["sequence"]}') != token:
                add('blank', _blank_question(project, blank), [blank['sequence']], token=token)
    problems_src[:] = source_problems(project)
    blocks = sample_blocks(project.assignments)
    if len(blocks) > 1 and not any(i['kind'] in ('input', 'structure') for i in issues) \
            and state.get('blocks_acknowledgement') != blocks_token(project):
        add('blocks', _blocks_question(project, blocks), [q for b in blocks for q in (b['before'], b['after'])],
            table=[['Block', 'Blank before', 'Samples', 'Blank after']] + block_rows(project, blocks))
    if problems_src and state['source_acknowledgement'] != digest(problems_src):
        add('source', 'Your files do not agree. Continue with the measurement file?\n'
            'The averages in the file from the instrument software are different from the measurements:\n'
            + '\n'.join(problems_src[:10]) +
            '\nIf you click Yes, Plasmatti uses only the measurement file, and the exported files are marked "for review only". '
            'Otherwise, go back to Step 1 and add the right files.')
    _standards_summary(project, {s: '' for s in row_problems})
    return finish()


def identification_summary(project, report=None):
    """Short text used on Results: what was identified and from what evidence."""
    report = report or (project.automatic_run or {}).get('last_check') or {}
    c = report.get('counts', {})
    overrides = len((project.automatic_run or {}).get('overrides', {}))
    rec = project.method_recognition or {}
    lib_ = library()
    def n(count, word):
        return f'{count} {word}{"" if count == 1 else "s"}'
    parts = [', '.join([n(c.get('Sample', 0), 'sample'), n(c.get('Sample blank', 0) + c.get('Both blanks', 0), 'sample blank'),
                        n(c.get('Standard', 0), 'standard'), n(c.get('Standard blank', 0) + c.get('Both blanks', 0), 'standard blank')])
             + (f', {c.get("Ignore", 0)} ignored (rinse/cleanup)' if c.get('Ignore') else ''),
             'Method: ' + _method_summary(project.settings.method, rec, lib_),
             f'Analyst identification decisions: {overrides}']
    blocks = sample_blocks(project.assignments)
    if len(blocks) > 1:
        parts.insert(1, f'{len(blocks)} blocks of samples, each corrected with its own sample blanks ('
                     + '; '.join(f'{b["before"]} and {b["after"]}' for b in blocks) + ')')
    if report.get('review_only'):
        parts.append('REVIEW-ONLY: a source discrepancy was acknowledged.')
    return ' | '.join(parts)


def analyze_identified(project):
    """Check the run identification and, when nothing is open, calculate the results (see core.analyze).

    Raises ValueError listing the open items otherwise."""
    report = inspect_run(project)
    if not report['ready']:
        raise ValueError('Identification needs attention:\n' + '\n'.join(i['message'] for i in report['issues']))
    analysis = core.analyze(project)
    analysis.notes.append('Automatic run identification: no unresolved identification items. This is NOT analytical QC approval.')
    if report['review_only']:
        analysis.notes.append('REVIEW-ONLY: analyst acknowledged a source discrepancy. Resolve the conflicting export before laboratory reporting.')
    return analysis


DEMO_DIR = resources.demo_folder()              # the demo is written here when used
DEMO_FILE = 'Water samples.csv'
SOLID_DEMO_DIR = resources.demo_folder('solid')
SOLID_DEMO_FILE = 'Digested samples.csv'
DEMO_DISSOLUTION = 'Dissolution file.csv'


def demo_path():
    """The measurement file of the invented liquid demo."""
    resources.extract_demo()
    return str(DEMO_DIR / DEMO_FILE)


def solid_demo_paths():
    """The measurement file and the dissolution file of the invented solid demo."""
    resources.extract_demo('solid')
    return [str(SOLID_DEMO_DIR / SOLID_DEMO_FILE), str(SOLID_DEMO_DIR / DEMO_DISSOLUTION)]


def made_up_spectra(project):
    """The demos show invented spectra and calibrations."""
    return project.demo


def load_demo(prepared=False):
    """The invented demo session (no laboratory data). With prepared=True the preparation questions are answered
    as a person would (liquid, the dilutions written in the names accepted), for the command line."""
    paths = [demo_path()]
    details = {}
    readings, notes = importers.load_files(paths, details=details)
    project = core.make_project(readings, paths, demo=True, warnings=notes, source_comparison=details)
    project.settings.project = 'Demo session'
    if prepared:
        pass
        rows = preparation.rows_from_project(project)
        suggested = preparation.pending_suggestions(project)
        for row in rows:
            row.dilution = suggested.get(row.sequence, 1.0)
        preparation.apply_preparation(project, 'Liquid', rows, source='Demo: liquid, dilutions from the sample names',
                          reason='Demo session (command line)')
    return project


def load_solid_demo():
    """The invented solid demo: digested samples and a dissolution file."""
    measured, dissolution = solid_demo_paths()
    details = {}
    readings, notes = importers.load_files([measured], details=details)
    project = core.make_project(readings, [measured], demo=True, warnings=notes, source_comparison=details)
    project.settings.project = 'Solid demo session'
    project.extra_fields[dissolution_files.DISSOLUTION_KEY] = dissolution_files.read_dissolution_file(dissolution)
    return project


def check_real_demo():
    """`--check-demo`: import, identify and calculate the demo session without the desktop."""
    project = load_demo(prepared=True)
    before = digest([asdict(r) for r in project.readings])
    report = inspect_run(project)
    if before != digest([asdict(r) for r in project.readings]):
        raise AssertionError('Identification changed raw measurement records.')
    if not report['ready']:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 2
    pass
    analysis = analyze_identified(project)
    print(json.dumps({'identification': 'READY', 'method': project.settings.method,
                      'counts': report['counts'], 'raw_readings_unchanged': True,
                      'preparation_ready': preparation.preparation_status(project)['ready'],
                      'results': [{'element': r.element, 'result': r.reported, 'sd': r.sd_display,
                                   'units': r.units, 'status': r.status, 'category': r.category}
                                  for r in analysis.results]}, indent=2))
    return 0
