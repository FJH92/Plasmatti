"""The words of the results: the same sentences on the screen, in the Excel files and in the Word document."""
import html
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from . import core

DAGGER, DOUBLE_DAGGER, ARROW, STAR = '\u2020', '\u2021', '\u2191', '\u2605'


def names(items):
    """'A', 'A and B' or 'A, B and C'."""
    items = [str(x) for x in items]
    return items[0] if len(items) == 1 else ', '.join(items[:-1]) + ' and ' + items[-1] if items else ''


def limit_kind(kind):
    """LOQ or LOD ('DL' is the word of older projects)."""
    return 'LOD' if kind == 'DL' else kind


def _mark(r, name):
    return name in (getattr(r, 'marks', None) or [])


def above_highest(r):
    """True when the result is above the highest standard."""
    return any(n.startswith('Above the highest standard') for n in r.notes)


def special_texts(r, all_marks=True):
    """What is special about a result, as short sentences without a full stop. all_marks=False leaves out what a mark
    next to the number already says (the standards, the sample blank and the recommended dilution)."""
    out = []
    if 'BLOCKED' in r.flags:
        return ['Not calculated']
    if all_marks and getattr(r, 'dilution_used', None) is False:
        out.append('Another dilution is recommended')
    elif all_marks and getattr(r, 'dilution_used', None):
        out.append('Recommended dilution')
    if above_highest(r):
        # when another dilution of the sample is recommended, there is nothing to measure again
        out.append('Above the highest standard' + ('' if getattr(r, 'dilution_used', None) is False else '. Dilute and measure again'))
    if all_marks and _mark(r, 'STANDARD_OFF'):
        out.append(f'A standard was more than {100 * core.STANDARD_CHECK_TOLERANCE:.0f} % wrong')
    if all_marks and _mark(r, 'BLANKS_DIFFER'):
        out.append('The sample blanks before and after it were different')
    if all_marks and _mark(r, 'BLANK_OFF'):
        out.append('The sample blank was not close to zero')
    for f in r.flags:
        if f == 'HIGH_CORRECTED_RSD':
            out.append(f'High scatter (RSD above {core.CORRECTED_RSD_LIMIT:g} %)')
        elif f == 'NEGATIVE':
            out.append('Zero or negative result')
        elif f == 'SUMMARY_ONLY':
            out.append('Only the average is in the file')
        elif f == 'MISSING_SD':
            out.append('No SD')
        elif f == 'ONE_STANDARD':
            out.append('Only the low standard could be used')
        elif f == 'OTHER_BLANK':
            out.append('Corrected with the other standard blank')
        elif f == 'OTHER_WAVELENGTH':
            out.append(f'Calculated at another wavelength ({r.channel})')
        elif f == 'BELOW_BY_TEST':
            out.append('It is below the limit only because a replicate was removed')
        elif f == 'DILUTIONS_DIFFER':
            out.append('The dilutions differ by more than 10 %')
        elif f == 'REVIEW':
            override = next((n for n in r.notes if 'regime override' in n or 'standard choice by the analyst' in n), '')
            out.append(f'{"Low" if "low-standard" in override else "High"} standard chosen by hand' if override else 'Check this result')
    if 'ONE_STANDARD' not in r.flags and any(n.startswith('Only the ') and 'standard was usable' in n for n in r.notes):
        out.append('Only the low standard could be used')
    if _mark(r, 'LIMIT_WINDOW'):
        out.append('Check the limit, because the points of the peak were changed')
    return out


def base_text(r):
    """'Above the limit', 'Below the limit (LOQ 0.013 mg/L)' or 'No limit'."""
    kind = next((f[6:] for f in r.flags if f.startswith('BELOW_')), '')
    if kind:
        return f'Below the limit ({limit_kind(kind)} {core.format_dl(float(f"{r.dl:.4g}"))} {r.units})'
    return 'No limit' if r.dl is None else 'Above the limit'


def status_text(r):
    """The status of one result in words. The limit is named when the result is below it or when nothing is special."""
    special = special_texts(r)
    if 'BLOCKED' in r.flags:
        return 'Not calculated'
    below = any(f.startswith('BELOW_') for f in r.flags)
    return '. '.join(([base_text(r)] if below or not special else []) + special)


def reason_text(r):
    """Why a result was not calculated."""
    return (r.notes[-1] if r.notes else 'See the detailed explanations').rstrip('.')


def remark(r):
    """The remark of one result in the review workbook: only what no mark in the table says already ('' for none)."""
    if 'BLOCKED' in r.flags:
        return f'Not calculated. {reason_text(r)}.'
    special = special_texts(r, all_marks=False)
    return '. '.join(special) + '.' if special else ''


def group_label(key, has_limits=True):
    """The name of a group of results, as on the filter buttons of Step 5."""
    return {'ok': 'Above the limit' if has_limits else 'No limit', 'below_limit': 'Below the limit',
            'attention': 'Needs attention', 'blocked': 'Not calculated'}[key]


def has_limits(analysis):
    """True when at least one result has a limit."""
    return any(r.dl is not None for r in analysis.results)


# --- the marks and the lines under the table ------------------------------------------------------------------

def mark_lines(analysis):
    """One line for each mark that is used in the table."""
    used = {m for r in analysis.results for m in core.mark_symbols(r).strip()}
    lines = []
    if ARROW in used:
        lines.append(f'{ARROW} This result is above the highest standard, so it may be less accurate.')
    if DAGGER in used:
        lines.append(f'{DAGGER} A standard was more than {100 * core.STANDARD_CHECK_TOLERANCE:.0f} % wrong, so this result may '
                     'be less accurate.')
    if DOUBLE_DAGGER in used:
        differ = any(_mark(r, 'BLANKS_DIFFER') for r in analysis.results)
        lines.append(f'{DOUBLE_DAGGER} ' + ('The sample blanks before and after this sample were different' if differ else
                                            'The sample blank was not close to zero') + ', so this result may be less accurate.')
    return lines


def dilution_lines(analysis):
    """The lines about samples that were measured at more than one dilution."""
    starred = [r for r in analysis.results if _mark(r, 'RECOMMENDED')]
    against = defaultdict(list)
    for r in analysis.results:
        if core.NO_DILUTION_RECOMMENDED in r.dilution_note:
            against[r.dilution_group].append(r.element)
    refused = ['No dilution is recommended for these samples, because the least diluted result is below the limit and a diluted one is '
               'above it: ' + '; '.join(f'{name} ({", ".join(sorted(els))})' for name, els in against.items())
               + '. Check the names, the dilutions and the blanks.'] if against else []
    if not starred:
        return refused
    lines = [f'{STAR} Plasmatti recommends this dilution of the sample for this element. All dilutions are shown.']
    unchecked = defaultdict(list)
    for r in starred:
        if core.NOT_CHECKED_START in r.dilution_note:
            unchecked[r.dilution_group].append(r.element)
    if unchecked:
        lines.append('These recommended results could not be compared with another dilution: '
                     + '; '.join(f'{name} ({", ".join(sorted(els))})' for name, els in unchecked.items()) + '.')
    return lines + refused


def other_wavelength_lines(analysis):
    """One line for each result that was calculated at another wavelength than the rest of its element, with the limit
    there: the table shows only the limit of the wavelength of the element."""
    out = []
    for r in analysis.results:
        if 'OTHER_WAVELENGTH' in r.flags and 'BLOCKED' not in r.flags:
            limit = f', where the {limit_kind(r.limit_kind)} is {core.format_dl(float(f"{r.dl:.4g}"))} {r.units}' if r.dl is not None else ''
            out.append(f'{r.element} of {r.report_name} was calculated at another wavelength ({r.channel}){limit}.')
    return out


def mass_basis(project):
    """What mg/kg refers to, for solid samples ('' for the others)."""
    st = project.settings
    if st.sample_type != 'Solid':
        return ''
    return 'the dry mass of the sample' if st.reporting_basis == 'dry' else 'the mass of the sample as it was weighed'


def table_lines(project, analysis, own_limits=False):
    """The lines under the table with the results. own_limits: the limits of the solid samples are listed separately."""
    st = project.settings
    lines = []
    kinds = sorted({limit_kind(r.limit_kind) for r in analysis.results if r.dl is not None}, reverse=True)
    meaning = {'LOQ': 'LOQ is the limit of quantification.', 'LOD': 'LOD is the limit of detection.'}
    diluted = any(abs(a.dilution - 1) > 1e-12 for a in project.assignments.values() if a.role == 'Sample' and a.report)
    kind = kinds[0] if len(kinds) == 1 else 'limit'
    if not kinds:
        lines.append('No limits were given for these results.')
    else:
        text = ' '.join(meaning.get(k, '') for k in kinds)
        if diluted and st.sample_type != 'Solid' and st.dilution_limit_policy == 'scale_with_dilution':
            text += ' For a diluted sample, it is multiplied by the dilution factor.'
        lines.append(text)
    lines += other_wavelength_lines(analysis)
    lines += mark_lines(analysis)
    if any(isinstance(r.report_sd, float) for r in analysis.results):
        lines.append('SD shows how much the replicates of one solution differ. It is not the total uncertainty of the result.')
    if st.sample_type == 'Solid':
        unit = core.report_unit(st)
        lines.append(f'{unit} refers to {mass_basis(project)}.')
        if kinds and st.limit_policy == 'sample_specific':
            if own_limits:
                lines.append(f'The {kind} depends on the mass, the volume and the dilution of each sample, so it is listed for each '
                             'sample.')
            lines.append(f'{kind if kind != "limit" else "Limit"} in mg/kg = {kind} in mg/L \u00d7 final volume (mL) / mass (g) \u00d7 '
                         'dilution factor')
    elif st.sample_type == core.SOLID_CALIBRATED:
        lines.append('The instrument was calibrated with solid standards, so its results are already in the solid.')
    lines += dilution_lines(analysis)
    if st.correction_model == 'instrument':
        lines.append('These are the results of the instrument. They were not corrected with the blanks and standards that were '
                     'measured with the samples.')
    else:
        lines.append('The results were corrected with the blanks and standards that were measured with the samples.')
    lines.append(f'How to cite Plasmatti: {core.APP_CITATION_TEXT}')
    return lines


def first_lines(project):
    """The lines in bold before the others: a demo, or files that did not agree."""
    out = []
    if project.demo:
        out.append('Demo. The data are invented, they are not real measurements.')
    if ((project.automatic_run or {}).get('last_check') or {}).get('review_only'):
        out.append('For review only. The averages in the file from the instrument software do not agree with the measurements.')
    return out


# --- rules, session and history ---------------------------------------------------------------------------------

CORRECTIONS = {'two_point': 'With the blank and both standards', 'single_standard': 'With the blank and one standard',
               'candidates': 'With the blank and one standard', 'instrument': 'No correction'}


def correction_words(settings):
    """The rule for the correction, as in Step 4."""
    return CORRECTIONS.get(settings.correction_model, settings.correction_model)


def correction_phrase(model):
    """The same inside a sentence, for example 'correction with the blank and both standards'."""
    text = CORRECTIONS.get(model, model or '')
    return 'correction ' + text[:1].lower() + text[1:] if text.startswith('With') else text[:1].lower() + text[1:]


def outlier_words(settings, limits=True):
    """The rule for outlying replicates, as in Step 4."""
    if not settings.auto_filter:
        return 'All replicates are kept'
    return core.replicate_test_name(settings.replicate_rule) + (', only for results at or above the limit' if limits else ', for all results')


def wavelength_words(project, analysis):
    """The rule that chose the wavelengths, with the standards that were really used."""
    rule = project.settings.channel_score
    unit = 'mg/L' if rule == 'mg_l' else '%'
    if rule == 'calibration' and 'calibration' in analysis.channel_basis.values():
        return 'Calibration standards of the instrument, smallest average error in %'
    return f'Standards measured with the samples, smallest average error in {unit}'


def limit_words(project):
    """Where the limits come from."""
    text = core.limit_table_words(project)
    if project.settings.method_source != 'master':
        return 'Limits of the method of this session'
    if text.startswith('No limit table'):
        return 'None'
    return 'Example limits for the demo' if text.startswith('Built-in') else f'Table of the user ({text})'


def measurement_words(project):
    """'10 samples, 2 sample blanks, 4 standards and 2 standard blanks'."""
    c = Counter(a.role for a in project.assignments.values())
    both = c.get('Both blanks', 0)
    parts = [(c.get('Sample', 0), 'sample'), (c.get('Sample blank', 0), 'sample blank'), (c.get('Standard', 0), 'standard'),
             (c.get('Standard blank', 0), 'standard blank'), (both, 'blank'), (c.get('Drift solution', 0), 'drift solution')]
    text = [f'{n} {word}{"" if n == 1 else "s"}' + (' for samples and standards' if word == 'blank' else '') for n, word in parts if n]
    if c.get('Ignore'):
        text.append(f'{c["Ignore"]} not used')
    return names(text)


def _local(stamp=None):
    when = datetime.fromisoformat(stamp) if stamp else datetime.now(timezone.utc)
    return when.astimezone()


def date_text(when=None):
    """'26 December 2026, 18:10' in the time of the computer."""
    when = when or _local()
    return f'{when.day} {when.strftime("%B %Y, %H:%M")}'


def session_rows(project, analysis):
    """[(name, value)] about the session and its rules: the sheet "Notes", the sheet "Information" and the Word document."""
    st = project.settings
    files = [Path(p).name for p in project.source_paths]
    rows = [('Session', core.run_name(st)), ('Date and time', date_text()), ('Software', f'{core.APP_NAME} {core.APP_VERSION}')]
    if files:
        rows.append(('Measurement file' if len(files) == 1 else 'Files', ', '.join(files)))
    if core.method_name(st):
        rows.append(('Method', core.method_name(st)))
    rows.append(('Sample type', core.SAMPLE_TYPE_NAMES.get(st.sample_type, st.sample_type)))
    rows.append(('Unit', core.report_unit(st) + (f', for {mass_basis(project)}' if mass_basis(project) else '')))
    rows.append(('Measurements', measurement_words(project)))
    return rows


def rule_rows(project, analysis):
    """[(name, value)] with the calculation rules."""
    st = project.settings
    wrong = sorted({c['element'] for c in getattr(analysis, 'standard_checks', None) or []}) if st.correction_model == 'instrument' else []
    correction = correction_words(st) + (f'. The standards of {names(wrong)} differ by more than 10 % from their known concentrations, so these results may be wrong.'
                                         if wrong else '')
    return [('Correction', correction), ('Outlying replicates', outlier_words(st, has_limits(analysis))),
            ('Wavelengths chosen with', wavelength_words(project, analysis)), ('Limits', limit_words(project))]


def standard_check_sentence(check):
    """'The 1 mg/L standard read 1.002 before and 0.848 after the samples.'"""
    level = f'{check["level"]:g}'
    seqs = check.get('sequences') or [None, None]
    shown = [f'{x:.3f}' if 0.01 <= abs(x) < 10 else f'{x:.4g}' for x in (check['before'], check['after'])]
    if seqs[0] == seqs[1] and seqs[0] is not None:
        return f'The {level} {check.get("unit", "mg/L")} standard read {shown[0]}.'
    return f'The {level} {check.get("unit", "mg/L")} standard read {shown[0]} before and {shown[1]} after the samples.'


def checks_to_show(analysis):
    """[(element, sentence)] for the standards that were too far from their known value."""
    by_element = defaultdict(list)
    for c in getattr(analysis, 'standard_checks', None) or []:
        by_element[c['element']].append(c)
    out = []
    for el, checks in sorted(by_element.items()):
        out.append((el, f'A standard was more than {100 * core.STANDARD_CHECK_TOLERANCE:.0f} % wrong. '
                    + ' '.join(standard_check_sentence(c) for c in checks) + f' The results marked with {DAGGER} may be less accurate.'))
    return out


def results_to_check(analysis, limit=40):
    """[(what, why)] for the sheet "Notes": the standards first, then every result with a remark. Many results of one
    element with the same remark share a row."""
    rows = checks_to_show(analysis)
    groups = defaultdict(list)
    for r in analysis.results:
        text = remark(r)
        if text:
            groups[(r.element, text)].append(r.report_name)
    single = sum(len(v) for v in groups.values()) <= limit
    for (el, text), who in groups.items():
        if single:
            rows += [(f'{el} in {name}', text) for name in who]
        else:
            shown = ', '.join(who[:4]) + (f' and {len(who) - 4} more' if len(who) > 4 else '')
            rows.append((f'{el} in {shown}', text))
    return rows


def _reason(event):
    text = (event.get('reason') or '').strip().rstrip('.')
    return f' Reason: {text}.' if text and not text.startswith(('Chosen on the Results page', 'Changed on the Results page')) else ''


def event_sentence(project, event):
    """(sentence, changed by hand?) for one recorded decision; None when it is not of interest to a reader."""
    action = event.get('action', '')
    sample = lambda q: getattr(project.assignments.get(q), 'sample_id', None) or f'measurement {q}'
    if action == 'calculation_rules':
        rules = event.get('rules', {})
        words = [correction_phrase(rules.get('correction_model')),
                 core.replicate_test_name(rules.get('replicate_rule')) if rules.get('auto_filter', True) else 'all replicates kept',
                 'calibration standards' if rules.get('channel_score') == 'calibration' else 'standards measured with the samples']
        text = ', '.join(w for w in words if w)
        return f'The calculation rules were confirmed: {text[:1].lower() + text[1:]}.', False
    if action == 'preparation_confirmed':
        rows = [r for r in event.get('rows', []) if r.get('report', True)]
        n = sum(abs(float(r.get('dilution') or 1) - 1) < 1e-12 for r in rows)
        kind = core.SAMPLE_TYPE_NAMES.get(event.get('sample_type'), event.get('sample_type') or '')
        text = f'The samples are {kind[:1].lower() + kind[1:]}.'
        if rows:
            text += (f' None of the {len(rows)} samples was diluted.' if n == len(rows) else
                     f' {n} of the {len(rows)} samples were not diluted, and {len(rows) - n} were diluted.' if n else
                     f' All {len(rows)} samples were diluted.')
        if event.get('sample_type') == 'Solid':
            text += f' The results refer to {"the dry mass" if event.get("reporting_basis") == "dry" else "the mass as it was weighed"}.'
        return text, False
    if action == 'replicate_exclusion':
        numbers = event.get('replicates') or []
        where = f'{event.get("channel", "")} in {sample(event.get("sequence"))}'
        if not numbers and event.get('reason') not in ('', None, 'Back to automatic', 'All replicates kept again'):
            return f'All replicates of {where} were used by hand.{_reason(event)}', True
        if not numbers:
            return f'The choice of replicates for {where} was set back to automatic.', False
        word = 'Replicate' if len(numbers) == 1 else 'Replicates'
        return f'{word} {names(numbers)} of {where} {"was" if len(numbers) == 1 else "were"} removed by hand.{_reason(event)}', True
    if action == 'standard_regime_decision':
        choice = event.get('choice')
        if choice not in ('low', 'high'):
            return f'The choice of the standard for {event.get("element")} in {sample(event.get("sequence"))} was set back to automatic.', False
        return f'The {choice} standard was chosen by hand for {event.get("element")} in {sample(event.get("sequence"))}.{_reason(event)}', True
    if action == 'spectral_window_applied':
        return f'{event.get("channel")} was calculated again from the spectra with other points for the peak or the background.', True
    if action == 'calibration_corrected':
        return calibration_sentence(event), True
    if action == 'calibration_correction_removed':
        return f'All calibration standards of {event.get("element")} are used again.', False
    if action == 'spectral_window_removed':
        return f'The points of {event.get("channel")} were set back to those of the instrument.', False
    if action == 'sample_blocks_confirmed':
        return 'The blocks of samples were confirmed.', False
    if action == 'unusual_blank_used':
        return (f'The blank of measurement {event.get("sequence")} failed or is very different from the other blanks. '
                'It was used as it is.'), False
    if action == 'run_design_confirmed':
        key = event.get('key', '')
        what = ('There is only one sample blank' if key == 'one_blank' else
                'Some samples have a sample blank on one side only' if key == 'blank_one_side' else
                'Some standards have no blank of their own, so the sample blank is used for them' if key == 'shared_blank' else
                'There is no standard for ' + names(key.split(':', 1)[-1].split('+')) if key.startswith('missing_standards') else
                'The standards were measured on one side of the samples only' if key == 'standards_one_side' else
                'Some standards were measured on one side of the samples only')
        return f'{what}. This was confirmed.', False
    if action == 'source_discrepancy_acknowledged':
        return ('The averages in the file from the instrument software do not agree with the measurements. Only the measurement file '
                'was used.', False)
    if action in ('master_table_applied', 'method_applied', 'method_recognized_automatically'):
        source = event.get('source') or event.get('method') or ''
        if source == core.MASTER_NAME:
            return 'The limits were taken from the example table of the demo.', False
        return (f'The limits were taken from "{source}".' if source else 'The limits were taken from the table of the user.'), False
    if action == 'limit_table_added':
        return (f'The limits were taken from the table "{event.get("file", "")}" '
                f'({"for every session" if event.get("used_for") == "every run" else "for this session"}).'), False
    if action == 'limit_table_removed':
        return f'The limits were removed {"for every session" if event.get("used_for") == "every run" else "for this session"}.', False
    if action == 'no_limit_table':
        return 'No limits were given.', False
    if action == 'example_limits_removed':
        return 'The example limits were removed, because these are not the data of a demo.', False
    if action == 'method_settings_reviewed':
        return f'The method {event.get("method", "")} was confirmed.', False
    if action == 'method_column_view_answered':
        return f'The column "{event.get("column", "")}" of the limits was read as {event.get("answer", "")}.', False
    return None


def identification_sentences(project):
    """[(time, sentence)] for the solutions whose type the user chose."""
    state = project.automatic_run or {}
    names_shown = {'Both blanks': 'blank for samples and standards', 'Ignore': 'not used'}
    out = []
    for event in state.get('events', []):
        if event.get('action') != 'identify_measurement':
            continue
        q = event.get('sequence')
        a = project.assignments.get(q)
        record = event.get('decision') or {}
        role = record.get('role') or getattr(a, 'role', '')
        text = f'Measurement {q}, "{record.get("sample_id") or getattr(a, "sample_id", "")}", was chosen as {names_shown.get(role, role.lower())}'
        contents = core.standard_contents(a) if a is not None and role == 'Standard' else ''
        out.append((record.get('time') or event.get('time') or '', text + (f' ({contents} mg/L)' if contents else '') + '.'))
    return out


def history(project):
    """[(time, sentence)] of everything that was decided, in the order of time."""
    out = [(e.get('time') or '', event_sentence(project, e)) for e in project.decision_log]
    rows = [(t, s[0]) for t, s in out if s] + identification_sentences(project)
    shown, seen = [], set()
    for t, s in sorted(rows, key=lambda x: x[0]):
        if (t, s) not in seen:
            seen.add((t, s))
            shown.append((date_text(_local(t)) if t else '', s))
    return shown


def calibration_sentence(record):
    """What was changed in the calibration of an element (a record of calibration.apply(), or its event)."""
    left = [f'{" ".join(str(s.get("name") or "a standard").split())} ({s["conc"]:g} mg/L)' for s in record.get('standards') or []]
    return (f'The calibration of {record.get("element")} was corrected. {len(left)} calibration standard{"" if len(left) == 1 else "s"} '
            f'{"was" if len(left) == 1 else "were"} left out: {names(left)}.')


def alarm_html(wrong, can_correct=True, most=4):
    """The alarm in Step 4 for "No correction" (HTML): which known standards read wrong, and what this means."""
    lines, first = [], wrong[0]
    for x in wrong[:most]:
        lines.append(f'{html.escape(x["element"])}: known {x["level"]:g} mg/L, measured {x["reading"]:.3g} mg/L '
                     f'({abs(x["pct"]):.0f} % {"higher" if x["pct"] > 0 else "lower"})')
    rest = [x['element'] for x in wrong[most:]]
    if rest:
        shown = rest if len(rest) <= 6 else rest[:5] + [f'{len(rest) - 5} more elements']
        lines.append(f'The standards of {html.escape(names(shown))} also differ by more than 10 %.')
    return ('<b>With "No correction", your results may be wrong, because some standards differ by more than 10 % from their known '
            'concentrations:</b>'
            '<ul style="margin-top:2px; margin-bottom:2px;">' + ''.join(f'<li>{x}</li>' for x in lines) +
            f'</ul>Your samples may have the same error. For example, your {html.escape(first["element"])} results may also be about '
            f'{abs(first["pct"]):.0f} % too {"high" if first["pct"] > 0 else "low"}.')


def alarm_text(wrong):
    """The alarm for "No correction" as plain text, with all elements (command line and reports)."""
    return ('With "No correction", the results may be wrong, because some standards differ by more than 10 % from their known concentrations: '
            + '; '.join(f'{x["element"]} {x["pct"]:+.0f} %' for x in wrong) + '. The samples may have the same error.')


def changes_by_hand(project, analysis=None):
    """The sentences about what the user changed in the calculation and that still counts, or ['None']."""
    last = {}
    for e in project.decision_log:
        s = event_sentence(project, e)
        if s is None or e.get('action') not in ('replicate_exclusion', 'standard_regime_decision', 'spectral_window_applied',
                                                'spectral_window_removed', 'calibration_corrected',
                                                'calibration_correction_removed'):
            continue
        family = next((x for x in ('spectral', 'calibration') if e['action'].startswith(x)), e['action'])
        last[(family, e.get('sequence'), e.get('channel') or e.get('element'))] = s
    out = [text for text, by_hand in last.values() if by_hand]
    out += [f'{ch} was chosen by hand.' for ch, cfg in sorted(project.channels.items()) if cfg.manual_select and cfg.enabled]
    out += [f'{ch} was not used.' for ch, cfg in sorted(project.channels.items()) if not cfg.enabled]
    return out or ['None']


NOTE_TEXTS = (
    (r'^Primary source: (.+?) \[.*$', r'The measurements were read from \1.'),
    (r'^Nonstandard replicate counts: \[(.+)\].*$', None),
    (r'^.*: \d+ mapped positions;.*$', ''),
    (r'^Preference order and limits:.*$', ''),
    (r'^The file has no calibration standards.*$', 'The file has no calibration standards of the instrument, so the wavelengths were '
                                                  'chosen with the standards measured with the samples.'),
    (r'^Automatic run identification:.*$', ''),
    (r'^REVIEW-ONLY:.*$', ''),
)


def note_sentences(analysis):
    """The notes of the import and the calculation that a reader needs, in plain sentences."""
    out = []
    for note in analysis.notes:
        text = str(note)
        for pattern, new in NOTE_TEXTS:
            m = re.match(pattern, text)
            if m and new is None:
                text = f'The number of replicates is not the same in all measurements ({names(m[1].split(", "))}).'
            elif m:
                text = re.sub(pattern, new, text)
            if m:
                break
        if text and text not in out:
            out.append(text)
    return out


# --- the choice of the wavelengths ------------------------------------------------------------------------------

def wavelength_error(project, analysis, element, channel):
    """The average error that was used to compare this wavelength with the others of the element (None: no value)."""
    if analysis.channel_basis.get(element) == 'calibration':
        found = analysis.calibration_scores.get(channel)
        return found['score'] if found else None
    return analysis.channel_scores.get(channel)


def why_wavelength(project, analysis, element, channel):
    """Why a wavelength is used ('' for the others, except when it cannot be used at all)."""
    cfg = project.channels[channel]
    if not cfg.enabled:
        return 'Switched off'
    error = wavelength_error(project, analysis, element, channel)
    if analysis.selected_channels.get(element) != channel:
        return '' if error is not None else 'No usable standard'
    basis = analysis.channel_basis.get(element)
    enabled = [c for c, x in project.channels.items() if x.enabled and core.split_channel(c)[0] == element]
    if basis == 'analyst':
        return 'Chosen by hand'
    if len(enabled) == 1:
        return 'The only wavelength'
    if error is None:
        return 'There is no standard to compare the wavelengths' + (', so your priority was used' if cfg.preference_order else '')
    errors = [e for e in (wavelength_error(project, analysis, element, c) for c in enabled) if e is not None]
    if error <= min(errors) + 1e-12:
        return 'Smallest error'
    if basis != 'calibration' and cfg.preference_order == 1:
        margin = 100 * project.settings.relative_preference_tolerance
        return (f'Your preferred wavelength, and no other one is more than {margin:g} % better' if margin else
                'Your preferred wavelength')
    return 'Smallest error of the wavelengths that can be used'
