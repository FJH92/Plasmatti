"""Every calculation written out as text, recomputed and compared with the results."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from datetime import timezone
from pathlib import Path
from statistics import mean
from statistics import stdev
import math

from . import calibration
from . import core
from . import wording
from . import spectra


# --------------------------------------------------------------------------
# Calculations explained: every result written out as equations. The plain text is the
# second calculation (used by the tests and as the worked examples); the export
# writes it as a Word report (write_calculation_docx, below).
# --------------------------------------------------------------------------

CALC_TEXT_NAME = 'Calculations explained.txt'


# --------------------------------------------------------------------------
# The arithmetic of the check is written here a second time, separately from the engine (core.py): the Dixon
# and Grubbs tests with their own tables of critical values, the RSD, the interpolation by position and the test whether the
# replicates lie on both sides of the low standard. Only the choice of readings (which blanks, standards and
# drift readings bracket a sample) is taken from the engine; the arithmetic on them is done here.
# --------------------------------------------------------------------------

# Dixon's Q, 95 %, two-sided: Rorabacher, Anal. Chem. 63 (1991) 139-146, Table I (r10).
_Q95 = {3: 0.970, 4: 0.829, 5: 0.710, 6: 0.625, 7: 0.568, 8: 0.526, 9: 0.493, 10: 0.466}


def _q_test(values):
    """Dixon's Q for the more extreme end of the sorted values (the larger end when both ends are equal).
    Returns (index of the outlier or None, Q, Q_crit, 'largest' / 'smallest' / '')."""
    n = len(values)
    if n not in _Q95:
        return None, None, None, ''
    ranked = sorted(enumerate(values), key=lambda iv: (iv[1], iv[0]))
    lowest, second = ranked[0][1], ranked[1][1]
    highest, next_ = ranked[-1][1], ranked[-2][1]
    width = highest - lowest
    if width <= 0:
        return None, 0.0, _Q95[n], ''
    gap_high, gap_low = (highest - next_) / width, (second - lowest) / width
    if gap_high >= gap_low:
        q, i, side = gap_high, ranked[-1][0], 'largest'
    else:
        q, i, side = gap_low, ranked[0][0], 'smallest'
    return (i if q > _Q95[n] else None), q, _Q95[n], side


# Grubbs' test, 95 %, two-sided: G_crit = (n - 1)/sqrt(n) * sqrt(t^2/(n - 2 + t^2)), t the upper 0.05/(2n) point of
# Student's t with n - 2 degrees of freedom (Grubbs, Technometrics 11 (1969) 1-21). Values computed separately
# from the engine, which calculates them with its own t distribution.
_G95 = {3: 1.154304851, 4: 1.481250000, 5: 1.715037312, 6: 1.887145118, 7: 2.019968508, 8: 2.126645087, 9: 2.215004223,
        10: 2.289954084, 11: 2.354730052, 12: 2.411559518, 13: 2.462032869, 14: 2.507320853, 15: 2.548307772, 16: 2.585676341,
        17: 2.619963640, 18: 2.651599120, 19: 2.680931097, 20: 2.708245646, 21: 2.733780357, 22: 2.757734525, 23: 2.780276821,
        24: 2.801551162, 25: 2.821681238, 26: 2.840774076, 27: 2.858922851, 28: 2.876209134, 29: 2.892704711, 30: 2.908473060}


def _pair(a, b):
    """Two numbers with three decimals, or with as many as are needed to see which one is larger."""
    d = 3
    while d < 9 and a != b and f'{a:.{d}f}' == f'{b:.{d}f}':
        d += 1
    return f'{a:.{d}f}', f'{b:.{d}f}'


def _g_test(values):
    """Grubbs' G for the replicate farthest from the mean (the larger end when both are equally far).
    Returns (index of the outlier or None, G, G_crit, 'largest' / 'smallest' / '')."""
    n = len(values)
    if n not in _G95:
        return None, None, None, ''
    m = sum(values) / n
    s = math.sqrt(sum((v - m) ** 2 for v in values) / (n - 1))
    ranked = sorted(enumerate(values), key=lambda iv: (iv[1], iv[0]))
    if s <= 0:
        return None, 0.0, _G95[n], ''
    up, down = (ranked[-1][1] - m) / s, (m - ranked[0][1]) / s
    if up >= down:
        g, i, side = up, ranked[-1][0], 'largest'
    else:
        g, i, side = down, ranked[0][0], 'smallest'
    return (i if g > _G95[n] else None), g, _G95[n], side


def _rsd(values):
    """100 x sample SD / |mean| (infinite with fewer than two values or a zero mean and a nonzero SD)."""
    if len(values) < 2:
        return math.inf
    m, s = mean(values), stdev(values)
    if abs(m) < 1e-14:
        return 0.0 if abs(s) < 1e-14 else math.inf
    return 100.0 * s / abs(m)


def _between(x, x0, y0, x1, y1):
    """The value at position x on the straight line through (x0, y0) and (x1, y1); y0 when x0 == x1."""
    if x1 == x0:
        return y0
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


def _both_sides(signals, s_low):
    """True when some signals are below and some above the low standard's reading."""
    return len(signals) >= 2 and min(signals) < s_low < max(signals)


def _n(x, digits=6):
    """A number for the text: up to `digits` significant figures, no exponent for normal sizes."""
    if x is None:
        return '-'
    if not math.isfinite(x):
        return 'infinite' if x > 0 else '-infinite'
    if x == 0:
        return '0'
    text = f'{x:.{digits}g}'
    if 'e' in text:
        mag = abs(x)
        text = f'{x:.{max(0, digits - 1 - int(math.floor(math.log10(mag))))}f}' if 1e-9 < mag < 1e12 else text
    return text


def _standard_blank_for(project, standard_seq, first, last):
    """The standard blank the program subtracts from a standard (same rule as the engine)."""
    side_before = standard_seq < first
    blanks = [b for b in project.assignments.values() if b.role in ('Standard blank', 'Both blanks')
              and b.sequence < standard_seq and (b.sequence < first if side_before else b.sequence > last)]
    return max(blanks, key=lambda b: b.sequence) if blanks else None


def _correction_text(w, st, model):
    """The blank subtraction and the correction with the standards, for the rules of the run."""
    w('  B(i)       sample blank at measurement i, linear between the sample blanks before (a) and after (b)')
    w('             the samples:  B(i) = B(a) + (i - a)/(b - a) × (B(b) - B(a));   y = x̄ - B(i)')
    w('  S          corrected standard reading = standard reading - the standard blank measured before it')
    w('  S_L(i)     reading of the standard with nominal level L at measurement i (linear between before and after):')
    w('             S_L(i) = S_before + (i - p)/(q - p) × (S_after - S_before),  p, q = standard measurements')
    if model == 'two_point':
        w('  Correction: calibration line through the blank (0), the low (L1) and the high (L2) standard:')
        w('             if y ≤ S_L1(i):  C = y × L1 / S_L1(i)                              (line through zero and L1)')
        w('             if y > S_L1(i):  C = L1 + (y - S_L1(i)) × (L2 - L1) / (S_L2(i) - S_L1(i))   (line through L1 and L2)')
        w('             i.e. y = a × C + b with slope a = (S_L2 - S_L1)/(L2 - L1) and intercept b = S_L1 - a × L1.')
        w('             s is divided by the slope of the line used. When the kept replicates lie on both sides of')
        w('             S_L1(i), each replicate is converted with its own line; C and SD are their mean and SD.')
    elif model == 'single_standard':
        w(f'  Correction: one standard. T = {_n(st.high_standard_boundary_fraction)} × high level. If the raw mean x̄ ≤ T the low')
        w('             standard is used, otherwise the high one (unless the analyst chose). f = S_L(i) / L;  C = y / f.')
    else:
        w(f'  Correction: one standard, asking when unclear. f_L(i) = S_L(i) / L;  C_low = y / f_low;  C_high = y / f_high;')
        w(f'             T = {_n(st.high_standard_boundary_fraction)} × high level. Low if only C_low ≤ T; high if only C_high > T;')
        w('             otherwise the analyst decides.')


def _rules_text(w, project, solid, dry, unit):
    st = project.settings
    model, rule = st.correction_model, st.replicate_rule
    w('SYMBOLS AND RULES (settings of this run)')
    w('-' * 100)
    w('  i          measurement number (the instrument sequence number) of the sample')
    w('  x_1..x_n   the replicate concentrations exported by the instrument (mg/L in the measured solution)')
    w('  x̄, s       mean and standard deviation (n - 1) of the replicates; RSD = 100 × s / x̄ (%)')
    if not st.auto_filter:
        w('  Replicates: removal is switched OFF for this run; all replicates are kept.')
    elif rule == 'dixon':
        w("  Replicates: Dixon's Q test at 95 % on the most extreme replicate (the smallest or the largest):")
        w('             Q = |suspect - nearest replicate| / (largest - smallest); the suspect is removed only if')
        w('             Q > Q_crit (3 replicates 0.970, 4: 0.829, 5: 0.710, 6: 0.625, 7: 0.568). One test only.')
        w('             With a limit, the test is used only for results at or above it.')
    elif rule == 'grubbs':
        w("  Replicates: Grubbs' test at 95 % (two-sided) on the replicate farthest from the mean:")
        w('             G = |suspect - x̄| / s; the suspect is removed only if G > G_crit')
        w('             (4 replicates 1.481, 5: 1.715, 6: 1.887, 7: 2.020, 8: 2.127, 10: 2.290). One test only.')
        w('             With a limit, the test is used only for results at or above it.')
    w('             If nothing is removed, the instrument\'s own mean and SD are used (they have more digits')
    w('             than the exported replicates); otherwise x̄ and s are recalculated from the kept replicates.')
    if model == 'instrument':
        w('  Correction: none. C = x̄, the concentration from the instrument\'s own calibration. The sample blanks and the')
        w('             standards measured before and after the samples are only checked: a standard more than '
          f'{100 * core.STANDARD_CHECK_TOLERANCE:.0f} %')
        w('             from its nominal value is marked \u2020, and a sample blank that reads more than the limit and more than')
        w('             10 % of the result is marked \u2021.')
    else:
        _correction_text(w, st, model)
    w('  D          additional dilution of the sample')
    if solid:
        w('  m, V       sample mass (g) and final solution volume (mL)' + ('; dry mass m_dry = m × (1 - moisture/100)' if dry else ''))
        w('  Result     = C × V / m × D  (mg/kg)')
    else:
        w('  Result     = C × D  (mg/L)')
    if unit not in ('mg/kg', 'mg/L'):
        factor = core.unit_choices(st.sample_type)[unit]
        w(f'  Unit       results, SD and limits are reported in {unit}: value in {"mg/kg" if solid else "mg/L"} × {_n(factor)}')
    w('  Limit      the limit (LOQ) of the wavelength' + (' × D' if st.dilution_limit_policy == 'scale_with_dilution' else '')
      + ('; for solids the method table mg/kg value' if solid and st.limit_policy == 'lab_stored'
         else '; for solids the mg/L limit × V/m × D' if solid else '') + '.')
    w('             A result below the limit is reported as "<limit" with SD "n/a".')
    w('  Rounding   results below 10: 3 decimals; below 100: 2; below 1000: 1; otherwise 0. SD: one more decimal.')
    w('             The rule is applied in mg/L or mg/kg; in another unit the decimals move with the unit.')
    unit_s = '%' if st.channel_score != 'mg_l' else 'mg/L'
    expr = '|S - L| / L × 100' if st.channel_score != 'mg_l' else '|S - L|'
    if st.channel_score == 'calibration':
        w('  Wavelength choice: the calibration standards of the instrument (level L, without the blank) are read back on the')
        w('             instrument\'s own calibration line. Average error = mean of |read back - L| / L × 100 (%). The')
        w('             wavelength with the smallest average error is used, among those with all the calibration')
        w('             standards of the element (and with a limit, when any has one). A wavelength without a value for more')
        w('             than half of the samples (saturated in them) is not used when another one has values.')
        w('             An element without calibration standards in the file is chosen with the standards measured with the samples:')
    w(f'  {"Check standards:  " if st.channel_score == "calibration" else "Wavelength choice:"} score = mean of {expr} over the low and the high standard, before and after')
    w(f'             the samples ({unit_s}; smaller is better). The best preference-1 wavelength is kept unless its')
    w(f'             score is more than {_n(100 * st.relative_preference_tolerance)} % worse than the best preference-2 wavelength.')
    w('  Preference and limits: ' + core.limit_table_words(project) + '.')
    w('')


def calculation_text(project, analysis):
    """All calculations of the run as plain text. Every number is recomputed here from the
    instrument values and compared with the program's own result; any difference is written
    as a line starting with 'CHECK:' (there should be none)."""
    text, checks, _ = calculation_model(project, analysis)
    return text, checks


def calculation_model(project, analysis):
    """(text, checks, model): the plain-text explanation plus the same numbers in a structure
    (used for the Word report). model = {'elements': [{element, chosen, channels, sentence,
    standards, standard_checks, blanks, limit, results: [(result, text lines, record)]}]}."""
    st = project.settings
    solid = st.sample_type == 'Solid'
    dry = solid and st.reporting_basis == 'dry'
    unit = core.report_unit(st)
    ctx = core.CorrectionContext(project)
    book = ctx.book
    first, last = ctx.first, ctx.last
    names = {a.sequence: a for a in project.assignments.values()}
    out = []
    if st.sample_type == core.SOLID_CALIBRATED:
        # calibrated with solid standards: the instrument's concentrations are in the solid already
        def w(line):
            out.append(line.replace('mg/L', 'mg/kg'))
    else:
        w = out.append
    checks = []
    model = {'elements': []}

    def check(label, ours, program, rel=1e-7, abs_=1e-9):
        if ours is None or program is None:
            return
        if not math.isclose(ours, program, rel_tol=rel, abs_tol=abs_):
            line = f'CHECK: {label} recomputed here as {ours!r}, the program has {program!r}.'
            checks.append(line)
            w('    ' + line)

    def flag(line):
        checks.append(line)
        w('    ' + line)

    rule = '=' * 100
    w(f'{core.APP_NAME} - CALCULATIONS EXPLAINED')
    w(rule)
    w(f'Run:            {st.project or "(no name)"}')
    w(f'Method:         {core.method_name(st) or "(not named)"}')
    w(f'Sample type:    {st.sample_type}' + (f' (reporting basis: {"dry mass" if dry else "as weighed"})' if solid else ''))
    w(f'Unit:           {unit}')
    w(f'Generated:      {datetime.now(timezone.utc).isoformat(timespec="seconds")} (UTC)')
    w(f'Files:          ' + '; '.join(Path(p).name for p in project.source_paths))
    w('')
    w('Every result below is written out with the numbers that were used. Concentrations are in mg/L of the')
    w('measured solution unless stated. Numbers are shown with up to 6 significant figures; the program')
    w('calculates with full precision, so the last digit of a hand calculation can differ slightly.')
    w('')
    _rules_text(w, project, solid, dry, unit)

    by_element = defaultdict(list)
    for r in analysis.results:
        by_element[r.element].append(r)
    for element in sorted(by_element):
        results = sorted(by_element[element], key=lambda r: r.sequence)
        chosen = analysis.selected_channels.get(element)
        windows = (project.extra_fields or {}).get(spectra.SPECTRAL_KEY) or {}
        el = {'element': element, 'chosen': chosen, 'channels': [], 'standards': [], 'standard_checks': [],
              'blanks': [], 'limit': '', 'results': [], 'sentence': '',
              # wavelengths of this element worked out again from the spectra (G4)
              'spectral': [f'{c}: {windows[c]["note"]} The instrument\'s own values are kept in the project file.'
                           for c in sorted(windows) if core.split_channel(c)[0] == element and windows[c].get('note')],
              'calibration': calibration.report_sentences(project, element)}
        model['elements'].append(el)
        w(rule)
        w(f'ELEMENT {element}')
        w(rule)
        channels = sorted(c for c in project.channels if core.split_channel(c)[0] == element and project.channels[c].enabled)
        w('Wavelength choice')
        on_calibration = analysis.channel_basis.get(element) == 'calibration'
        el['basis'] = analysis.channel_basis.get(element, 'check')
        readback = core.readback_points(project)
        for ch in channels:
            cfg = project.channels[ch]
            if on_calibration:
                points = [] if ch in windows else (readback.get(ch) or [])
                row = {'channel': ch, 'preference': cfg.preference_order, 'terms': [], 'score': None, 'chosen': ch == chosen,
                       'readback': points}
                el['channels'].append(row)
                tail = '   <- chosen' if ch == chosen else ''
                if not points:
                    w(f'  {ch:<24}: no calibration standards on this wavelength' + tail)
                    continue
                errors = [100 * abs(back - lvl) / lvl for lvl, back in points]
                row['score'] = sum(errors) / len(errors)
                w(f'  {ch:<24}: ' + ', '.join(f'{_n(lvl)} mg/L reads {_n(back)}' for lvl, back in points) + ';  ('
                  + ' + '.join(f'{x:.2f}' for x in errors) + f')/{len(errors)} = {_n(row["score"], 4)} %' + tail)
                check(f'average error of {ch}', row['score'], (analysis.calibration_scores.get(ch) or {}).get('score'))
                continue
            stds = ctx.standards(element, ch)
            levels = sorted(stds)
            pref = f'preference {cfg.preference_order}' if cfg.preference_order else 'no preference'
            row = {'channel': ch, 'preference': cfg.preference_order, 'terms': [], 'score': None, 'chosen': ch == chosen}
            el['channels'].append(row)
            if len(levels) >= 2 and analysis.channel_scores.get(ch) is None:
                w(f'  {ch:<24} ({pref}): the high standard does not read higher than the low standard, no score'
                  + ('   <- chosen' if ch == chosen else ''))
            elif len(levels) >= 2 or (levels and analysis.channel_scores.get(ch) is not None):
                terms = [(lvl, v) for lvl in sorted({levels[0], levels[-1]}) for _, v in stds[lvl]]
                row['terms'] = [(lvl, v, 100 * (v - lvl) / lvl, abs(v - lvl)) for lvl, v in terms]
                if st.channel_score != 'mg_l':
                    score = sum(100 * abs(v - lvl) / lvl for lvl, v in terms) / len(terms)
                    row['score'] = score
                    parts = ' + '.join(f'{100 * abs(v - lvl) / lvl:.2f}' for lvl, v in terms)
                    w(f'  {ch:<24} ({pref}): ({parts})/{len(terms)} = {_n(score, 4)} %' + ('   <- chosen' if ch == chosen else ''))
                else:
                    score = sum(abs(v - lvl) for lvl, v in terms) / len(terms)
                    row['score'] = score
                    w(f'  {ch:<24} ({pref}): (' + ' + '.join(f'|{_n(v)} - {_n(lvl)}|' for lvl, v in terms)
                      + f')/{len(terms)} = {_n(score, 4)}' + ('   <- chosen' if ch == chosen else ''))
                check(f'score of {ch}', score, analysis.channel_scores.get(ch))
            else:
                w(f'  {ch:<24} ({pref}): no complete low and high standard pair, no score'
                  + ('   <- chosen' if ch == chosen else ''))
        el['sentence'] = _choice_sentence(project, analysis, channels, chosen)
        w('  ' + el['sentence'])
        for text in el['spectral'] + el['calibration']:
            w('  ' + text)
        if not chosen:
            continue
        cfg = project.channels[chosen]
        w('')
        stds = ctx.standards(element, chosen)
        uncorrected = st.correction_model == 'instrument'
        w(f'Standards ({chosen}); ' + ('S = reading (checked only)' if uncorrected else 'S = reading - standard blank'))
        for lvl in sorted(stds):
            fix = getattr(ctx, 'blank_fixes', {}).get((element, chosen), {})
            for label, (seq, value) in zip(('before', 'after '), stds[lvl]):
                a = names.get(seq)
                b = None if uncorrected else _standard_blank_for(project, seq, first, last)
                if fix and fix['side'] == label.strip():
                    # this side's own standard blank read as much as a standard; the other side's was used
                    b = project.assignments.get(fix['used_seq'], b)
                try:
                    raw = book[(seq, chosen)].raw_mean
                    braw = book[(b.sequence, chosen)].raw_mean if b else None
                except (KeyError, ValueError):
                    raw = braw = None
                el['standards'].append({'level': lvl, 'when': label.strip(), 'seq': seq, 'name': a.sample_id if a else '',
                                        'raw': raw if braw is not None else None, 'blank_seq': b.sequence if b else None,
                                        'blank': braw, 'S': value, 'pct': 100 * (value - lvl) / lvl})
                if raw is not None and braw is not None:
                    w(f'  {_n(lvl)} mg/L {label}: measurement {seq} "{a.sample_id if a else ""}" {_n(raw)} - standard blank '
                      f'(measurement {b.sequence}) {_n(braw)} = {_n(value)}   ({100 * (value - lvl) / lvl:+.1f} % of nominal)')
                    check(f'{element} {_n(lvl)} mg/L standard {label.strip()}', raw - braw, value)
                else:
                    w(f'  {_n(lvl)} mg/L {label}: measurement {seq}: S = {_n(value)}')
        for c in getattr(analysis, 'standard_checks', None) or []:
            if c['element'] == element:
                el['standard_checks'].append(f'A standard was more than {100 * core.STANDARD_CHECK_TOLERANCE:.0f} % wrong. ' + wording.standard_check_sentence(c))
                w('  Standard check: ' + core.standard_check_text(c))
        sb = sorted(a.sequence for a in project.assignments.values() if a.role in ('Sample blank', 'Both blanks'))
        if sb:
            vals = []
            for s in sb:
                try:
                    vals.append(f'measurement {s} = {_n(book[(s, chosen)].raw_mean)}')
                    el['blanks'].append((s, book[(s, chosen)].raw_mean))
                except (KeyError, ValueError):
                    vals.append(f'measurement {s} = no value')
                    el['blanks'].append((s, None))
            w('Sample blanks: ' + '; '.join(vals))
        el['limit'] = (f'{cfg.limit_kind or "DL"} {_n(cfg.dl_mg_l)} mg/L' + (f', {_n(cfg.dl_mg_kg)} mg/kg' if cfg.dl_mg_kg is not None else '')
                       + (f'  ({cfg.limit_source})' if cfg.limit_source else ''))
        w('Limit: ' + el['limit'])
        w('')
        for r in results:
            start, rec = len(out), {}
            _explain_result(w, check, flag, project, analysis, ctx, r, cfg, solid, dry, unit, rec)
            el['results'].append((r, out[start:], rec))
    w(rule)
    w(f'{len(analysis.results)} results written out. Recomputation differences (CHECK lines): {len(checks)}.')
    w('How to cite Plasmatti: ' + core.APP_CITATION_TEXT)
    return '\n'.join(out) + '\n', checks, model


def _choice_sentence(project, analysis, channels, chosen):
    """'Ca 317.933 axial is used. It has the smallest error.' The rule is worked out again here; a difference is a CHECK."""
    test = _choice_check(project, analysis, channels, chosen)
    if 'CHECK' in test or not chosen:
        return test
    why = wording.why_wavelength(project, analysis, core.split_channel(chosen)[0], chosen)
    text = {'Smallest error': 'It has the smallest error', 'Chosen by hand': 'It was chosen by hand',
            'The only wavelength': 'It is the only wavelength of this element',
            'Smallest error of the wavelengths that can be used': 'It has the smallest error of the wavelengths that can be used'}.get(why)
    if text is None:
        text = 'It is your' + why[4:] if why.startswith('Your') else why
    return f'{chosen} is used. {text}.'


def _choice_check(project, analysis, channels, chosen):
    """The choice worked out again with the numbers (the same rule as core.choose_channels)."""
    sc = analysis.channel_scores
    tol = project.settings.relative_preference_tolerance
    u = ' %' if project.settings.channel_score != 'mg_l' else ''
    if chosen and project.channels[chosen].manual_select:
        return f'Used: {chosen}, chosen by the analyst.'
    basis = analysis.channel_basis.get(core.split_channel(chosen)[0]) if chosen else ''
    if basis == 'calibration':
        return _calibration_sentence(project, analysis, channels, chosen)
    if basis == 'none' and project.settings.correction_model == 'instrument':
        return f'Used: {chosen} (no standards to compare the wavelengths).'
    usable = [c for c in channels if sc.get(c) is not None]
    one = [c for c in usable if project.channels[c].preference_order == 1]
    two = [c for c in usable if project.channels[c].preference_order == 2]
    if not usable:
        return f'Used: {chosen} (no wavelength has complete standards; its results cannot be calculated).'
    expected = (min(one, key=lambda c: (sc[c], c)) if one and not two else
                min(usable, key=lambda c: (sc[c], c)) if not one else None)
    if one and two:
        b1, b2 = min(one, key=lambda c: (sc[c], c)), min(two, key=lambda c: (sc[c], c))
        expected = b1 if sc[b1] <= sc[b2] * (1 + tol) + 1e-12 else b2
    if expected != chosen:
        return f'Used: {chosen}. CHECK: the rule written here would give {expected}.'
    if one and two:
        limit = sc[b2] * (1 + tol)
        if sc[b1] <= limit + 1e-12:
            return (f'Best preference 1: {b1} ({_n(sc[b1], 4)}{u}); best preference 2: {b2} ({_n(sc[b2], 4)}{u}). '
                    f'{_n(sc[b1], 4)} ≤ {_n(1 + tol)} × {_n(sc[b2], 4)} = {_n(limit, 4)}, so preference 1 is kept. Used: {chosen}')
        return (f'Best preference 1: {b1} ({_n(sc[b1], 4)}{u}); best preference 2: {b2} ({_n(sc[b2], 4)}{u}). '
                f'{_n(sc[b1], 4)} > {_n(1 + tol)} × {_n(sc[b2], 4)} = {_n(limit, 4)}, so preference 2 is used. Used: {chosen}')
    if one:
        return f'Only preference-1 wavelengths have complete standards; the best one is used: {chosen}'
    return f'No preference-1 wavelength has complete standards; the lowest score is used: {chosen}'


def _calibration_sentence(project, analysis, channels, chosen):
    """The choice with the calibration standards, worked out again here."""
    cal = analysis.calibration_scores
    ready = {c: cal[c] for c in channels if c in cal
             and (project.settings.correction_model == 'instrument' or analysis.channel_scores.get(c) is not None)}
    samples = [a.sequence for a in project.assignments.values() if a.role == 'Sample']
    values = {(r.sequence, r.channel) for r in project.readings
              if not r.instrument_error and (r.replicates or r.instrument_mean is not None)}
    filled = {c: x for c, x in ready.items() if sum((q, c) in values for q in samples) >= len(samples) / 2}
    ready = filled or ready
    most = max((len(x['standards']) for x in ready.values()), default=0)
    full = {c: x['score'] for c, x in ready.items() if len(x['standards']) == most}
    solid_calibrated = project.settings.sample_type == core.SOLID_CALIBRATED
    limited = {c: x for c, x in full.items()
               if (project.channels[c].dl_mg_kg if solid_calibrated else project.channels[c].dl_mg_l) is not None}
    pool = limited or full
    expected = min(pool, key=lambda c: (pool[c], c)) if pool else None
    if expected != chosen:
        return f'Used: {chosen}. CHECK: the rule written here would give {expected}.'
    text = f'Smallest average error of the calibration standards: {_n(full[chosen], 4)} %. Used: {chosen}'
    better = [c for c in channels if c in cal and c not in pool and cal[c]['score'] < full[chosen]]
    if better:
        text += ('. Not compared: ' + ', '.join(better) + ' (without all the calibration standards, without a value for '
                 'more than half of the samples, without a limit, or without usable standards measured with the samples)')
    return text


def _explain_result(w, check, flag, project, analysis, ctx, r, cfg, solid, dry, unit, rec=None):
    rec = {} if rec is None else rec
    cfg = project.channels.get(r.channel, cfg)       # the result's own wavelength, also when it is another one (G5)
    st = project.settings
    a = project.assignments[r.sequence]
    book = ctx.book
    head = f'{r.element}, {r.report_name} (measurement {r.sequence}, position {r.position}'
    if r.sample_id != r.report_name:
        head += f', instrument name "{r.sample_id}"'
    w(head + f') - {r.channel}')
    reading = book.get((r.sequence, r.channel))
    if reading is None:
        rec['stop'] = 'Not measured at this wavelength'
        w('  Not calculated: this wavelength was not measured for this sample.')
        w('')
        return
    if reading.instrument_error:
        rec['stop'] = f'No value in the instrument file ({reading.instrument_error})'
        w(f'  Not calculated: the instrument file has no value ({reading.instrument_error}).')
        w('')
        return
    values = list(reading.replicates)
    summary = st.statistics_basis == 'instrument_when_unfiltered'
    removed_idx = []
    rec['values'] = values
    if values:
        w(f'  Replicates (mg/L): {", ".join(_n(v) for v in values)}')
        initial = reading.instrument_rsd if summary and reading.instrument_rsd is not None else _rsd(values)
        w(f'  RSD = {_n(initial, 4)} %' + (' (instrument value)' if summary and reading.instrument_rsd is not None else ''))
        grubbs = st.replicate_rule == 'grubbs'
        test_name = "Grubbs' test" if grubbs else "Dixon's test"
        letter, short = ('G', 'Grubbs') if grubbs else ('Q', 'Dixon')
        by_hand = ((a.replicate_exclusions or {}).get(r.channel) or {})
        by_hand_ids = sorted({int(i) for i in by_hand.get('replicates', [])})
        if by_hand_ids:
            removed_idx = [i - 1 for i in by_hand_ids]
            why = by_hand.get('reason', '')
            w(f'    Removed by hand: replicate {", ".join(map(str, by_hand_ids))}'
              + (f' ({why})' if why else '') + f'; {test_name} is not used for this result.')
            rec['test'] = 'by hand'
        elif by_hand:
            w(f'    All replicates used, chosen by hand ({by_hand.get("reason", "")}); {test_name} is not used for this result.')
            rec['test'] = 'by hand'
        elif not st.auto_filter:
            w('    Replicate removal is switched off: all replicates kept.')
        elif len(values) < 4:
            w(f'    {short} test not used with {len(values)} replicates: at least 3 are always kept; all kept.')
            rec['test'] = 'none (3 replicates)'
        else:
            idx, q, crit, side = _g_test(values) if grubbs else _q_test(values)
            if q is None:
                w(f'    {short} test not possible with {len(values)} replicates (it is used with 4 to {30 if grubbs else 10}); all kept.')
            else:
                shown_q, shown_crit = _pair(q, crit)
                order = sorted(values)
                if grubbs:
                    m_ = sum(values) / len(values)
                    s_ = math.sqrt(sum((v - m_) ** 2 for v in values) / (len(values) - 1))
                    far = order[-1] if side == 'largest' else order[0]
                    w(f'    Grubbs: x̄ = {_n(m_)}, s = {_n(s_)}; suspect = {side or "none"} {_n(far)}; '
                      f'G = |{_n(far)} - {_n(m_)}| / {_n(s_)} = {shown_q}')
                elif side == 'largest':
                    w(f'    Dixon: suspect = largest {_n(order[-1])}; Q = ({_n(order[-1])} - {_n(order[-2])}) / ({_n(order[-1])} - {_n(order[0])})'
                      f' = {shown_q}')
                elif side == 'smallest':
                    w(f'    Dixon: suspect = smallest {_n(order[0])}; Q = ({_n(order[1])} - {_n(order[0])}) / ({_n(order[-1])} - {_n(order[0])})'
                      f' = {shown_q}')
                else:
                    w('    Dixon: all replicates equal; Q = 0.')
                rec['test'] = f'{letter} {shown_q} ' + ('≤' if idx is None else '>') + f' {shown_crit}'
                if idx is None:
                    w(f'    {letter} = {shown_q} ≤ {letter}_crit {shown_crit} ({len(values)} replicates): no outlier, all replicates kept.')
                elif any(n.startswith('Below the limit:') and 'not applied' in n for n in r.notes):
                    rec['test'] += ' (below limit)'
                    w(f'    {letter} = {shown_q} > {letter}_crit {shown_crit}, but the result without removal is below the limit: all replicates kept.')
                else:
                    w(f'    {letter} = {shown_q} > {letter}_crit {shown_crit}: replicate {idx + 1} ({_n(values[idx])}) is an outlier and is removed.')
                    removed_idx = [idx]
        rec['removed'] = [i + 1 for i in removed_idx]
        kept_ids = [i + 1 for i in range(len(values)) if i not in removed_idx]
        if r.category != 'blocked' and kept_ids != list(r.kept_indices):
            flag(f'CHECK: kept replicates here {kept_ids}, the program kept {list(r.kept_indices)}.')
        if removed_idx:
            kv = [values[i - 1] for i in kept_ids]
            xbar, s = mean(kv), (stdev(kv) if len(kv) > 1 else reading.raw_sd)
            w(f'  x̄ = ({" + ".join(_n(v) for v in kv)})/{len(kv)} = {_n(xbar)} mg/L;  s = {_n(s)} mg/L;  '
              f'RSD = {_n(_rsd(kv), 4)} %')
        else:
            xbar, s = reading.raw_mean, reading.raw_sd
            if summary and reading.instrument_mean is not None:
                w(f'  x̄ = {_n(xbar)} mg/L, s = {_n(s)} mg/L (the instrument\'s mean and SD of all replicates)')
            else:
                w(f'  x̄ = {_n(xbar)} mg/L, s = {_n(s)} mg/L')
    else:
        xbar, s = reading.raw_mean, reading.raw_sd
        w(f'  No replicates exported; instrument mean x̄ = {_n(xbar)} mg/L, SD = {_n(s)} mg/L (no replicate rule possible).')
    rec['xbar'], rec['s'] = xbar, s
    if not removed_idx:
        check(f'{r.element} {r.report_name} mean', xbar, r.original_mean)
    if r.category == 'blocked' and not any('BOUNDARY_REVIEW' in n for n in r.notes):
        rec['stop'] = r.notes[-1] if r.notes else 'Not calculated'
        w('  Not calculated: ' + (r.notes[-1] if r.notes else 'see the notes in Detailed calculations.xlsx'))
        w('')
        return
    drift_model = any(n.startswith(core.DRIFT_NOTE_START) for n in r.notes)
    if st.correction_model == 'instrument':
        C, local, s_override = xbar, 1.0, None
        rec['segment'] = 'instrument'
        w(f'  No correction: C = x̄ = {_n(C)} mg/L (the instrument\'s own calibration)')
        levels = sorted(core._for_sample(ctx, r.sequence).standards(r.element, r.channel))
        high = levels[-1] if levels else math.inf
        for n in r.notes:
            if n.startswith(core.BLANK_OFF_START):
                w('  ' + n)
    elif drift_model:
        try:
            b0, b1 = core._bracket_samples(project.assignments, r.sequence, ('Sample blank', 'Both blanks'),
                                           one_side=True)
            f, text = core.drift_correction(project, book, r.channel, r.sequence)
            f0, _ = core.drift_correction(project, book, r.channel, b0)
            f1, _ = core.drift_correction(project, book, r.channel, b1)
            B0, B1 = book[(b0, r.channel)].raw_mean * f0, book[(b1, r.channel)].raw_mean * f1
        except (KeyError, ValueError) as exc:
            rec['stop'] = str(exc)
            w(f'  Not calculated: {exc}')
            w('')
            return
        w(f'  No standard of {r.element} in this run: corrected with the drift solution ({text}).')
        B = B0 if b0 == b1 else _between(r.sequence, b0, B0, b1, B1)
        if b0 == b1:
            w(f'  Blank (measurement {b0}) × its own drift factor {_n(f0)}: B = {_n(B)} mg/L')
        else:
            w(f'  Blanks × their own drift factors: measurement {b0} {_n(B0)}, measurement {b1} {_n(B1)}; '
              f'B({r.sequence}) = {_n(B)} mg/L')
        C = xbar * f - B
        w(f'  C = x̄ × f - B = {_n(xbar)} × {_n(f)} - ' + (f'({_n(B)})' if B < 0 else _n(B)) + f' = {_n(C)} mg/L')
        rec['B'], rec['y'], rec['segment'] = B, C, 'drift solution'
        check(f'{r.element} {r.report_name} blank', B, r.blank)
        local, s_override, high = 1 / f, None, math.inf
    else:
        try:
            b0, b1 = core._bracket_samples(project.assignments, r.sequence, ('Sample blank', 'Both blanks'),
                                           one_side=True)
            B0, B1 = book[(b0, r.channel)].raw_mean, book[(b1, r.channel)].raw_mean
        except (KeyError, ValueError) as exc:
            rec['stop'] = str(exc)
            w(f'  Not calculated: {exc}')
            w('')
            return
        B = B0 if b0 == b1 else _between(r.sequence, b0, B0, b1, B1)
        y = xbar - B
        rec['B'], rec['y'] = B, y
        if b0 == b1:
            w(f'  B({r.sequence}) = {_n(B0)} mg/L (the only sample blank, measurement {b0}; not interpolated)')
        else:
            w(f'  B({r.sequence}) = {_n(B0)} + ({r.sequence} - {b0})/({b1} - {b0}) × ({_n(B1)} - {_n(B0)}) = {_n(B)} mg/L')
        w(f'  y = x̄ - B = {_n(xbar)} - {_n(B)} = {_n(y)} mg/L')
        if r.blank is not None:
            check(f'{r.element} {r.report_name} blank', B, r.blank)
        stds = core._for_sample(ctx, r.sequence).standards(r.element, r.channel)
        levels = sorted(stds)
        low, high = levels[0], levels[-1]
        S = {}
        for lvl in sorted({low, high}):
            (p, sp), (q, sq) = stds[lvl]
            S[lvl] = _between(r.sequence, p, sp, q, sq)
            if p == q:
                w(f'  S_{_n(lvl)}({r.sequence}) = {_n(sp)} (standards on one side of this sample only: measurement {p}; '
                  'not interpolated)')
            else:
                w(f'  S_{_n(lvl)}({r.sequence}) = {_n(sp)} + ({r.sequence} - {p})/({q} - {p}) × ({_n(sq)} - {_n(sp)}) = {_n(S[lvl])}')
        model = st.correction_model
        s_override = None
        if low == high:
            # Only the low standard is usable: line through zero and that standard (extended above it).
            local = S[low] / low
            C = y / local
            rec['segment'] = f'{_n(low)} std only'
            if len(core._planned_levels(project, r.element)) == 1:
                w(f'  The run has one standard for {r.element} ({_n(low)} mg/L): line through zero and this standard:')
            else:
                w(f'  Only the {_n(low)} mg/L standard is usable (the higher standard has no usable value):')
            w(f'  C = y × {_n(low)} / S_{_n(low)} = {_n(y)} × {_n(low)} / {_n(S[low])} = {_n(C)} mg/L'
              + ('   (above the standard: extrapolated)' if y > S[low] else ''))
            check(f'{r.element} {r.report_name} slope', local, r.cal_slope)
        elif model == 'two_point':
            slope = (S[high] - S[low]) / (high - low)
            intercept = S[low] - slope * low
            if y <= S[low]:
                C = y * low / S[low]
                local = S[low] / low
                rec['segment'] = f'0 to {_n(low)}'
                w(f'  y ≤ S_{_n(low)}: line through zero and the low standard:  C = {_n(y)} × {_n(low)} / {_n(S[low])} = {_n(C)} mg/L')
            else:
                C = low + (y - S[low]) / slope
                local = slope
                rec['segment'] = f'{_n(low)} to {_n(high)}'
                w(f'  y > S_{_n(low)}: line through both standards, slope a = ({_n(S[high])} - {_n(S[low])}) / ({_n(high)} - {_n(low)}) = {_n(slope)}')
                w(f'  C = {_n(low)} + ({_n(y)} - {_n(S[low])}) / {_n(slope)} = {_n(C)} mg/L   (intercept b = {_n(intercept)} mg/L)')
            check(f'{r.element} {r.report_name} slope', local, r.cal_slope)
            kv = [values[i] for i in range(len(values)) if i not in removed_idx]
            ys = [v - B for v in kv]
            if _both_sides(ys, S[low]):
                def conc(v):
                    return v * low / S[low] if v <= S[low] else low + (v - S[low]) / slope
                cs = [conc(v) for v in ys]
                C, s_override = mean(cs), stdev(cs)
                rec['segment'] = 'both lines'
                w(f'  The kept replicates lie on both sides of S_{_n(low)} = {_n(S[low])}, so each replicate is converted with its own line:')
                w(f'  C_i = {", ".join(_n(c) for c in cs)} mg/L;  C = mean = {_n(C)} mg/L;  SD = {_n(s_override)} mg/L')
        else:
            f = {lvl: S[lvl] / lvl for lvl in (low, high)}
            T = st.high_standard_boundary_fraction * high
            override = a.standard_overrides.get(r.element, '')
            c_low, c_high = y / f[low], y / f[high]
            w(f'  f_{_n(low)} = {_n(S[low])} / {_n(low)} = {_n(f[low])};   f_{_n(high)} = {_n(S[high])} / {_n(high)} = {_n(f[high])}')
            if model == 'single_standard':
                if override in ('low', 'high'):
                    level = low if override == 'low' else high
                    w(f'  The {override} standard was chosen by hand.')
                else:
                    level = low if xbar <= T else high
                    w(f'  Raw mean x̄ = {_n(xbar)} ' + ('≤' if xbar <= T else '>') + f' T = {_n(T)}  ->  the {"low" if level == low else "high"} standard is used.')
            else:
                w(f'  C_low  = {_n(y)} / {_n(f[low])} = {_n(c_low)} mg/L   ' + ('≤' if c_low <= T else '>') + f' T = {_n(T)}')
                w(f'  C_high = {_n(y)} / {_n(f[high])} = {_n(c_high)} mg/L   ' + ('>' if c_high > T else '≤') + f' T = {_n(T)}')
                check(f'{r.element} {r.report_name} C_low', c_low, r.low_candidate_mg_l)
                check(f'{r.element} {r.report_name} C_high', c_high, r.high_candidate_mg_l)
                if r.category == 'blocked':
                    rec['stop'] = 'Choose the low or the high standard in Step 5'
                    w('  Both or neither fit: NOT CALCULATED until the analyst chooses the low or the high standard on the Results page.')
                    w('')
                    return
                lo_ok, hi_ok = c_low <= T, c_high > T
                if override in ('low', 'high'):
                    level = low if override == 'low' else high
                    w(f'  The {override} standard was chosen by hand.')
                elif lo_ok != hi_ok:
                    level = low if lo_ok else high
                else:
                    level = low if lo_ok else (low if y <= T else high)
            local = f[level]
            C = y / local
            rec['segment'] = f'{_n(level)} std'
            w(f'  C = {_n(y)} / {_n(local)} = {_n(C)} mg/L   (the {_n(level)} mg/L standard)')
            check(f'{r.element} {r.report_name} standard level', level, r.standard_level)
    check(f'{r.element} {r.report_name} concentration', C, r.corrected_mean_mg_l)
    top = high
    if C > top:
        w(f'  Note: {_n(C)} mg/L is above the highest standard ({_n(top)} mg/L): extrapolated; dilute and measure again.')
    sd_c = s_override if s_override is not None else (s / abs(local) if s is not None else None)
    D = a.dilution
    rec['C'], rec['D'], rec['above'] = C, D, C > top
    uf = core.unit_choices(st.sample_type)[unit]
    if solid:
        m = a.mass_g
        if dry:
            m_used = m * (1 - a.moisture_pct / 100)
            w(f'  m_dry = {_n(m)} × (1 - {_n(a.moisture_pct)}/100) = {_n(m_used)} g')
        else:
            m_used = m
        mult = D * a.volume_ml / m_used
        base = C * mult
        w(f'  Result = {_n(C)} × {_n(a.volume_ml)} mL / {_n(m_used)} g × {_n(D)} = {_n(base)} mg/kg')
        factor_text = f' × {_n(a.volume_ml)} / {_n(m_used)} × {_n(D)}'
    else:
        mult = D
        base = C * mult
        w(f'  Result = {_n(C)} × {_n(D)} = {_n(base)} mg/L')
        factor_text = f' × {_n(D)}' if D != 1 else ''
    sd_base = sd_c * mult if sd_c is not None else None
    if sd_base is not None:
        first_sd = _n(s_override) if s_override is not None else f'{_n(s)} / {_n(local)}'
        tail = '' if (s_override is not None and not factor_text) else factor_text + f' = {_n(sd_base)}'
        w(f'  SD     = {first_sd}' + tail + f' {"mg/kg" if solid else "mg/L"}')
    value, sdv = base * uf, (sd_base * uf if sd_base is not None else None)
    rec['value'], rec['sd'] = value, sdv
    if sdv is not None and r.report_sd is not None:
        check(f'{r.element} {r.report_name} SD', sdv, r.report_sd)
    if solid:
        rec['m'], rec['V'] = m_used, a.volume_ml
    if uf != 1.0:
        w(f'  In {unit}: {_n(base)} × {_n(uf)} = {_n(value)} {unit}' + (f';  SD {_n(sdv)} {unit}' if sdv is not None else ''))
    check(f'{r.element} {r.report_name} result', value, r.report_value)
    if r.dl is None:
        w(f'  No limit for this wavelength. Reported: {r.reported} {r.units}')
    else:
        if solid and st.limit_policy == 'lab_stored':
            how = (f'(method table {_n(cfg.dl_mg_kg)} mg/kg'
                   + (f' × D {_n(D)}' if st.dilution_limit_policy == 'scale_with_dilution' and D != 1 else '')
                   + (f' × {_n(uf)}' if uf != 1 else '') + ')')
        elif solid:
            how = f'({_n(cfg.dl_mg_l)} mg/L × V/m × D' + (f' × {_n(uf)}' if uf != 1 else '') + ')'
        elif (st.dilution_limit_policy == 'scale_with_dilution' and D != 1) or uf != 1:
            how = (f'({_n(cfg.dl_mg_l)} mg/L' + (f' × D {_n(D)}' if st.dilution_limit_policy == 'scale_with_dilution' and D != 1 else '')
                   + (f' × {_n(uf)}' if uf != 1 else '') + ')')
        else:
            how = ''
        below = value < r.dl
        w(f'  Limit {_n(r.dl)} {r.units} {how}'.rstrip() + f':  {_n(value)} ' + ('<' if below else '≥') + f' {_n(r.dl)}'
          + f'  ->  reported {r.reported}' + ('' if below else f' ± {r.sd_display}') + f' {r.units}')
        if not below:
            expected = core.format_report(value, uf=uf)
            if expected != r.reported:
                flag(f'CHECK: rounding here gives {expected}, the program reported {r.reported}.')
    if solid and r.solution_reported:
        w(f'  Digest solution (mg/L block): {_n(C)} × {_n(D)} = {_n(C * D)} mg/L -> reported {r.solution_reported}')
    w('')


def write_calculation_text(project, analysis, path):
    """Write the plain-text explanation of every calculation to `path` and return the checks it made."""
    text, checks = calculation_text(project, analysis)
    Path(path).write_text(text, encoding='utf-8')
    return checks
