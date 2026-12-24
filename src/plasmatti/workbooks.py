"""The exported files: report and review workbooks, detailed workbook, results CSV and audit."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Dict
import csv
import json
import math
import os
import re
import zipfile

from . import core
from . import methods
from . import spectra
from . import importers
from . import preparation
from . import identification
from . import history


# Export: researcher workbook + supporting analysis records.
#
# Output layout (a NEW folder every time; nothing is overwritten)::
#
#     <chosen folder>/<run name> - Plasmatti <date>[ (n)]/
#         ICP results - review.xlsx     the results for checking in the lab (coloured as on the Results page, with remarks)
#         ICP results - report.xlsx     the results for the researcher (no colours, remarks or marks; numbers stored rounded)
#         Detailed explanations.docx    Word report: the formulas, then per element the wavelength choice,
#                                       standards, one worked example and every sample
#         Detailed calculations.xlsx    the same numbers as tables (every replicate, blank, standard, decision)
#         Project.plasmati.json         the saved project (reopen it with "Open saved project")
#
# Results.csv and Audit.json are written only on request (extra_files=True).
#
# Numeric results stay numeric Excel cells with display formats; below-limit
# results are text such as ``<0.007`` with SD ``n/a``. User-controlled text is
# always written as a literal string (no formula execution).

LIMIT_MEANING = {'LOQ': 'Limit of quantification', 'LOD': 'Limit of detection', 'DL': 'Detection limit'}


def _first_lower(text):
    return text[:1].lower() + text[1:]


def _safe_name(text, fallback='Plasmatti run'):
    text = re.sub(r'[^\w.\- ()+]+', '_', str(text or ''), flags=re.U).strip(' ._')
    return (text or fallback)[:80]


def unique_output_folder(parent, run_name):
    """Create a new output folder "<run> - Plasmatti <date>" inside `parent` (with a number when the name is taken)
    and return its path."""
    if not str(parent or '').strip():
        raise ValueError('Choose the folder to save the results in.')
    parent = Path(parent).expanduser().resolve()     # a relative path (command line) means the current folder
    if parent.exists() and not parent.is_dir():
        raise ValueError('Output location exists but is not a folder.')
    parent.mkdir(parents=True, exist_ok=True)
    stem = f'{_safe_name(run_name)} - Plasmatti {datetime.now().strftime("%Y-%m-%d")}'
    for i in range(1, 10000):
        candidate = parent / (stem if i == 1 else f'{stem} ({i})')
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            continue
    raise RuntimeError('Unable to create an unused output folder.')


def save_workbook(wb, path):
    """Save an openpyxl workbook with Plasmatti named as its author and as the program that wrote it."""
    wb.properties.creator = core.APP_NAME
    wb.properties.lastModifiedBy = core.APP_NAME
    wb.save(path)
    _name_application(path)


def _name_application(path):
    """Replace the program name that openpyxl writes in docProps/app.xml by Plasmatti's name."""
    path = Path(path)
    app = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
           '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
           f'<Application>{core.APP_NAME}</Application></Properties>')
    tmp = path.with_name(path.name + '.part')
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            data = app.encode('utf-8') if info.filename == 'docProps/app.xml' else zin.read(info.filename)
            zout.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    os.replace(tmp, path)


def _literal_strings(wb):
    for sheet in wb.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith(('=', '+', '-', '@')):
                    cell.data_type = 's'
                elif isinstance(cell.value, float) and not math.isfinite(cell.value):
                    cell.value = None


def _csv_safe(text):
    text = str(text)
    return "'" + text if text.startswith(('=', '+', '-', '@', '\t', '\r')) else text


def _num_format(decimals):
    return '0' + ('.' + '0' * decimals if decimals else '')


def _round_half_up(x, decimals):
    """Normal rounding (0.0125 -> 0.013), not the round-half-to-even of Python's round()."""
    from decimal import Decimal, ROUND_HALF_UP
    if not isinstance(x, (int, float)) or isinstance(x, bool) or not math.isfinite(x):
        return x
    return float(Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP))


def _quant(r, solution=False):
    """(value cell, sd cell, numeric?) for one result in the researcher workbook."""
    if solution:
        if 'BLOCKED' in r.flags or r.solution_value is None:
            return 'BLOCKED', core.NO_SD, False
        if r.solution_reported.startswith('<'):
            return r.solution_reported, core.NO_SD, False
        return r.solution_value, (r.solution_sd if r.solution_sd is not None else core.NO_SD), True
    if 'BLOCKED' in r.flags or r.report_value is None:
        return 'BLOCKED', core.NO_SD, False
    if any(f.startswith('BELOW_') for f in r.flags):
        return r.reported, core.NO_SD, False
    return r.report_value, (r.report_sd if r.report_sd is not None else core.NO_SD), True


def element_order(project, analysis):
    """The elements of the results in the method's order, then the others alphabetically."""
    present = {r.element for r in analysis.results}
    order = [e for e in (project.method_element_order or []) if e in present]
    return order + sorted(present - set(order))


def remarks_for(results):
    """One line of remarks for the results of a sample that need attention or are blocked."""
    out = []
    for r in results:
        if r.category in ('attention', 'blocked'):
            words = {**{'MISSING_' + k: 'no reporting limit' for k in ('LOQ', 'LOD', 'DL')},
                     'NEGATIVE': 'zero or negative result', 'MISSING_SD': 'no SD available',
                     'ONE_STANDARD': 'only the low standard usable, extrapolated',
                     'HIGH_CORRECTED_RSD': ('imprecise' if r.correction_model == 'instrument' else
                                            'imprecise after blank subtraction') + f' (RSD above {core.CORRECTED_RSD_LIMIT:g} %)',
                     'OTHER_WAVELENGTH': f'calculated on {r.channel} (no value on the chosen wavelength)',
                     'OTHER_BLANK': 'standards corrected with the standard blank from the other side of the samples',
                     'DILUTIONS_DIFFER': 'the dilutions differ by more than 10 % (possible matrix effect)'}
            flags = [words.get(f, f) for f in r.flags if not f.startswith('BELOW_')]
            text = f'{r.element}: ' + ', '.join(flags)
            if 'BLOCKED' in r.flags and r.notes:
                text += f' ({r.notes[-1][:120]})'
            out.append(text)
    return '; '.join(out)


def _style_header(cell, fill='20334B'):
    from openpyxl.styles import Font, PatternFill, Alignment
    cell.fill = PatternFill('solid', fgColor=fill)
    cell.font = Font(bold=True, color='FFFFFF')
    cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)


def _paint_result(cell, r):
    """The same colours as on the Results page (background and text)."""
    from openpyxl.styles import Font, PatternFill
    bg, fg = core.CATEGORY_COLOURS[core.screen_category(r)]
    cell.fill = PatternFill('solid', fgColor=bg.lstrip('#'))
    cell.font = Font(color=fg.lstrip('#'), bold=core.screen_category(r) in ('attention', 'blocked'))


def _colour_key(ws, row, col):
    """One row: 'Colour key:' and the four groups in their own colours (as the filter buttons on screen)."""
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    ws.cell(row, col, 'Colour key:').font = Font(name='Arial', size=10, bold=True)
    c = col + 1
    edge = Side(style='thin', color='CBD5E1')
    for key in ('ok', 'below_limit', 'attention', 'blocked'):
        bg, fg = core.CATEGORY_COLOURS[key]
        span = 3 if key == 'attention' else 2
        ws.merge_cells(start_row=row, start_column=c, end_row=row, end_column=c + span - 1)
        for k in range(span):
            part = ws.cell(row, c + k)
            part.fill = PatternFill('solid', fgColor=bg.lstrip('#'))
            part.border = Border(top=edge, bottom=edge, left=edge if k == 0 else None,
                                 right=edge if k == span - 1 else None)
        cell = ws.cell(row, c, core.SCREEN_LABELS[key])
        cell.font = Font(name='Arial', size=10, color=fg.lstrip('#'), bold=key in ('attention', 'blocked'))
        cell.alignment = Alignment(horizontal='center')
        c += span + 1
    return row + 1


def _report_text(text):
    """'<0.5' is written '< 0.5' (with a space) in the results workbook."""
    return '< ' + text[1:] if isinstance(text, str) and text.startswith('<') and not text.startswith('< ') else text


def round_limit_up(x):
    """A limit rounded UP to a simple number, so that it is never lower than the calculated one: steps of 5 in the
    second digit (24.92 -> 25, 0.21 -> 0.25, 25.31 -> 30), steps of 1 when the number starts with 1
    (1.03 -> 1.1, 0.0123 -> 0.013), so a limit is never raised by more than about 25 %."""
    from decimal import Decimal, ROUND_CEILING
    v = Decimal(f'{float(x):.10g}')             # 1.3000000000000003 (floating-point noise) is 1.3, not above it
    if v <= 0:
        return float(v)
    e = v.adjusted()                             # position of the first digit
    lead = int(v.scaleb(-e))                     # the first digit
    step = Decimal(1 if lead == 1 else 5).scaleb(e - 1)
    return float((v / step).to_integral_value(rounding=ROUND_CEILING) * step)


def _limit_number_text(x):
    from decimal import Decimal
    return format(Decimal(repr(float(x))).normalize(), 'f')


COMMON_LIMIT_SPREAD = 1.5      # one limit per element only when the highest is at most 1.5 x the lowest


def report_rows(analysis):
    """The rows of the results workbooks: [(sequence, name)] in measurement order and {row: {element: result}}.
    Every dilution of a sample has its own row; the recommended result of each element carries a star
    (_dilution_choice)."""
    by_sample = defaultdict(dict)
    for r in analysis.results:
        by_sample[(r.sequence, r.report_name)][r.element] = r
    return sorted(by_sample, key=lambda k: k[0]), by_sample


def dilution_lines(analysis):
    """The lines under the table that explain the star, and which recommended results could not be checked."""
    starred = [r for r in analysis.results if 'RECOMMENDED' in (r.marks or [])]
    if not starred:
        return []
    lines = ['\u2605 after a value: the dilution Plasmatti recommends for this element of the sample. All dilutions are shown. '
             f'The star is on the least diluted result that agrees within {100 * core.DILUTION_AGREEMENT:.0f} % with the next dilution, '
             'or on the least diluted result when that one is below the limit.']
    open_ = defaultdict(list)
    for r in starred:
        if core.NOT_CHECKED_START in r.dilution_note:
            open_[r.dilution_group].append(r.element)
    if open_:
        lines.append('Recommended, but not checked with another dilution: '
                     + '; '.join(f'{name} ({", ".join(sorted(els))})' for name, els in open_.items()) + '.')
    return lines


def common_solid_limits(project, analysis):
    """For the researcher's report of solid samples with a limit per sample: per element, the average of the
    per-sample limits rounded up (round_limit_up), or None when the
    samples' limits differ too much (highest > 1.5 x lowest) and each sample keeps its own limit."""
    if project.settings.sample_type != 'Solid' or project.settings.limit_policy != 'sample_specific':
        return {}
    by_el = defaultdict(list)
    for r in analysis.results:
        # only results on the element's chosen wavelength (a result on another wavelength keeps its own limit)
        if (r.dl is not None and r.dl > 0 and 'BLOCKED' not in r.flags and r.dilution_used is not False
                and r.channel == analysis.selected_channels.get(r.element)):
            by_el[r.element].append(r.dl)
    out = {}
    for el, limits in by_el.items():
        out[el] = (round_limit_up(sum(limits) / len(limits)) if max(limits) <= COMMON_LIMIT_SPREAD * min(limits)
                   else None)
    return out


def _rounded_limit_text(text, uf=1.0):
    """'< 0.299820108' (a mg/kg limit calculated for one sample) as '< 0.300': the limit rounded with the result rule."""
    if not (isinstance(text, str) and text.startswith('< ')):
        return text
    try:
        x = float(text[2:])
    except ValueError:
        return text
    d = core.display_decimals(x, uf)
    return f'< {_round_half_up(x, d):.{d}f}'


def _mark_format(fmt, symbols):
    """A number format that shows the information marks after the number; the cell stays a number."""
    return fmt + (f'"{symbols}"' if symbols else '')


def _mark_words(r):
    """The information marks of one result in words."""
    words = []
    if 'RECOMMENDED' in (getattr(r, 'marks', None) or []):
        words.append('recommended dilution (\u2605)')
    if '\u2191' in core.mark_symbols(r):
        words.append('above the highest standard (\u2191)')
    if 'STANDARD_OFF' in (getattr(r, 'marks', None) or []):
        words.append(core.standard_off_words(r.correction_model) + ' (\u2020)')
    if 'BLANK_OFF' in (getattr(r, 'marks', None) or []):
        words.append(core.BLANK_OFF_WORDS + ' (\u2021)')
    if 'LIMIT_WINDOW' in (getattr(r, 'marks', None) or []):
        words.append('limit determined with the instrument\'s window; confirm it for the new window')
    return words


def _below_own_limit_remarks(results, common):
    """Results at or above the element's average limit but below their own sample's limit: the report shows them as
    "<" their own limit (F1), which is higher than the average shown in the limit row."""
    out = []
    for r in results:
        lim = common.get(r.element)
        if (lim is not None and any(f.startswith('BELOW_') for f in r.flags) and r.report_value is not None
                and r.report_value >= lim):
            out.append(f'{r.element}: below this sample\'s own limit ({r.dl:.4g} {r.units}), which is higher than the '
                       f'average limit ({_limit_number_text(lim)}); shown as "<" its own limit')
    return '; '.join(out)


def _remarks(results, common=None):
    """Remarks for one sample: quality flags, the information marks, and elements for which only the low
    standard was usable."""
    results = list(results)
    out = remarks_for(results)
    if common:
        extra = _below_own_limit_remarks(results, common)
        out = '; '.join(x for x in (out, extra) if x)
    marks = ', '.join(f'{r.element}{core.mark_symbols(r)}' for r in results if core.mark_symbols(r))
    low = ', '.join(f'{r.element}: only the low standard usable' for r in results
                    if any(n.startswith('Only the ') and 'standard was usable' in n for n in r.notes)
                    and 'ONE_STANDARD' not in r.flags)
    unchecked = ', '.join(r.element for r in results if 'RECOMMENDED' in (r.marks or [])
                          and core.NOT_CHECKED_START in r.dilution_note)
    dil = f'recommended, but not checked with another dilution: {unchecked}' if unchecked else ''
    window = ', '.join(r.element for r in results if 'LIMIT_WINDOW' in (r.marks or []))
    window = f'{window}: limit determined with the instrument\'s window; confirm it for the new window' if window else ''
    return '; '.join(x for x in [out, marks, low, dil, window] if x)


def write_researcher_workbook(project, analysis, path, prep_status=None, ident_summary='', colour=True):
    """The results for the researcher in a report layout (Arial 10; per element a box with
    the element, the unit and avg. | stdev.; thin borders round every value; the limit row and its meaning
    under the table). colour=False writes the same workbook in black and white."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = 'ICP results'
    solid = project.settings.sample_type == 'Solid'
    uf_report = core.unit_choices(project.settings.sample_type)[core.report_unit(project.settings)]
    elements = element_order(project, analysis)
    order, by_sample = report_rows(analysis)
    kinds = {r.limit_kind or 'DL' for r in analysis.results}
    kind = kinds.pop() if len(kinds) == 1 else 'Reporting limit'
    thin, medium = Side(style='thin'), Side(style='medium')
    font = Font(name='Arial', size=10)
    bold = Font(name='Arial', size=10, bold=True)
    col = 2
    weight_col = None
    if solid:
        col += 1
        weight_col = col
    blocks = [('solution', 'mg/L')] if solid and colour else []   # the researcher's report: mg/kg only
    blocks.append(('main', core.report_unit(project.settings)))
    common = common_solid_limits(project, analysis) if not colour else {}
    review_common = common_solid_limits(project, analysis) if colour else {}
    positions = []   # (block, element, column)
    for bi, (block, unit) in enumerate(blocks):
        if bi:
            col += 1   # empty separator column between the blocks
        for el in elements:
            col += 1
            positions.append((block, el, col))
            ws.cell(1, col, el)
            ws.cell(2, col, f'({unit})')
            ws.merge_cells(start_row=1, start_column=col, end_row=1, end_column=col + 1)
            ws.merge_cells(start_row=2, start_column=col, end_row=2, end_column=col + 1)
            ws.cell(3, col, 'avg.')
            ws.cell(3, col + 1, 'stdev.')
            col += 1
    last_col = col
    remarks_col = col + 2
    # header
    for r_ in (1, 2, 3):
        for c in range(2, last_col + 1):
            ws.cell(r_, c).font = bold
            ws.cell(r_, c).alignment = Alignment(horizontal='center', vertical='center')
    ws.cell(3, 2, 'Sample').alignment = Alignment(horizontal='center', vertical='bottom')
    ws.cell(1, 2).border = Border(left=thin, right=thin, top=thin)
    ws.cell(2, 2).border = Border(left=thin, right=thin)
    ws.cell(3, 2).border = Border(left=thin, right=thin, bottom=thin)
    if weight_col:
        # the Weight column has a thick line on both sides, from the top to the limit row
        ws.cell(2, weight_col, 'Weight')
        ws.cell(3, weight_col, '(g)')
        ws.cell(1, weight_col).border = Border(left=medium, right=medium, top=thin)
        ws.cell(2, weight_col).border = Border(left=medium, right=medium)
        ws.cell(3, weight_col).border = Border(left=medium, right=medium, bottom=thin)
    for _, _, c in positions:
        # element and unit: one thin box over avg. and stdev.; avg. and stdev. in thin boxes below
        ws.cell(1, c).border = Border(left=thin, top=thin)
        ws.cell(1, c + 1).border = Border(right=thin, top=thin)
        ws.cell(2, c).border = Border(left=thin)
        ws.cell(2, c + 1).border = Border(right=thin)
        for k in (0, 1):
            ws.cell(3, c + k).border = Border(left=thin, right=thin, top=thin, bottom=thin)
    if colour:
        ws.cell(3, remarks_col, 'Remarks (Plasmatti quality flags and marks)').font = bold
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    weight_box = Border(left=medium, right=medium, top=thin, bottom=thin)
    widths = defaultdict(int)
    row = 4
    for key in order:
        results = by_sample[key]
        name = ws.cell(row, 2, key[1])
        name.font, name.border = font, box
        name.alignment = Alignment(horizontal='right')
        if weight_col:
            a = project.assignments.get(key[0])
            wc = ws.cell(row, weight_col, a.mass_g if a is not None and a.mass_g is not None else core.NO_SD)
            if a is not None and a.mass_g is not None:
                wc.number_format = '0.0000'
            wc.font, wc.border = font, weight_box
            wc.alignment = Alignment(horizontal='right')
        for block, el, c in positions:
            r = results.get(el)
            if r is None:
                cells = (ws.cell(row, c, 'n/a'), ws.cell(row, c + 1, core.NO_SD))
                for cell in cells:
                    cell.font, cell.border = font, box
                    cell.alignment = Alignment(horizontal='right')
                continue
            value, sd, numeric = _quant(r, solution=(block == 'solution'))
            symbols = core.mark_symbols(r) if block == 'main' else ''
            lim = (common.get(el) if block == 'main' and r.channel == analysis.selected_channels.get(el)
                   and r.dilution_used is not False else None)
            own_limit = False
            if lim is not None and 'BLOCKED' not in r.flags:
                # one limit for the element (the average of the samples' limits, rounded up): below it is
                # "< limit". At or above it the number is shown, unless the result is below its own sample's
                # limit: then it stays "<" its own limit (F1: an average limit does not make it quantifiable).
                below_own = any(f.startswith('BELOW_') for f in r.flags)
                if r.report_value is not None and r.report_value >= lim and not below_own:
                    if not numeric:
                        value, sd, numeric = r.report_value, (r.report_sd if r.report_sd is not None else core.NO_SD), True
                elif r.report_value is not None and r.report_value >= lim:
                    own_limit = True
                else:
                    value, sd, numeric = '< ' + _limit_number_text(lim), core.NO_SD, False
            shown = _report_text(value)
            if (not numeric and block == 'main' and solid and (lim is None or own_limit)
                    and project.settings.limit_policy == 'sample_specific'):
                shown = _rounded_limit_text(shown, uf_report)
            if not numeric and symbols and isinstance(shown, str) and shown.startswith('<'):
                shown += symbols
            d = core.display_decimals(value, 1.0 if block == 'solution' else uf_report) if numeric else None
            if numeric and not colour:
                # black and white: the stored number is the rounded one (normal rounding, the shown decimals)
                shown = _round_half_up(value, d)
                if isinstance(sd, (int, float)):
                    sd = _round_half_up(sd, d + 1)
            vc = ws.cell(row, c, shown)
            sc = ws.cell(row, c + 1, sd)
            text = str(value)
            if numeric:
                vc.number_format = _mark_format(_num_format(d), symbols)
                text = f'{value:.{d}f}{symbols}'
                if isinstance(sd, (int, float)):
                    sc.number_format = _num_format(d + 1)
            widths[c] = max(widths[c], len(text))
            widths[c + 1] = max(widths[c + 1], len(f'{sd:.6g}' if isinstance(sd, float) else str(sd)))
            for cell in (vc, sc):
                cell.border = box
                cell.alignment = Alignment(horizontal='right')
                if colour:
                    _paint_result(cell, r)
                    cell.font = Font(name='Arial', size=10, color=cell.font.color, bold=cell.font.bold)
                else:
                    cell.font = font
        if colour:
            rem = ws.cell(row, remarks_col, _remarks(results.values(), review_common))
            rem.font = font
        row += 1
    # Limit row
    lim = ws.cell(row, 2, f'{kind} :')
    lim.font, lim.border = bold, box
    lim.alignment = Alignment(horizontal='right')
    if weight_col:
        wc = ws.cell(row, weight_col, core.NO_SD)
        wc.font, wc.border = bold, Border(left=medium, right=medium, top=thin, bottom=thin)
        wc.alignment = Alignment(horizontal='center')
    varied = False
    own_limits = []          # (element, column): no single limit, so each sample's limit is listed below
    for block, el, c in positions:
        rs = [by_sample[k][el] for k in order if el in by_sample[k]]
        if block == 'solution':
            ch = analysis.selected_channels.get(el) or (rs[0].channel if rs else '')
            base = project.channels[ch].dl_mg_l if ch in project.channels else None
        elif solid and project.settings.limit_policy == 'lab_stored':
            ch = analysis.selected_channels.get(el) or (rs[0].channel if rs else '')
            base = project.channels[ch].dl_mg_kg if ch in project.channels else None
        elif solid and common.get(el) is not None:
            base = common[el]
            varied = True
        elif solid:
            base = None
            varied = True
        else:
            ch = analysis.selected_channels.get(el) or (rs[0].channel if rs else '')
            # calibrated with solid standards: the limit in the solid (mg/kg), as each result uses
            calibrated_solid = project.settings.sample_type == core.SOLID_CALIBRATED
            base = ((project.channels[ch].dl_mg_kg if calibrated_solid else project.channels[ch].dl_mg_l)
                    if ch in project.channels else None)
        if base is not None and block != 'solution' and not (solid and common.get(el) is not None):
            base = float(f'{base * uf_report:.12g}')   # the limit in the unit of this block (0.01 mg/L = 10 µg/L)
        each = base is None and solid and block == 'main' and project.settings.limit_policy == 'sample_specific'
        if each:
            own_limits.append((el, c))
        cell = ws.cell(row, c, base if base is not None else ('see below' if each else 'missing'))
        if base is not None:
            cell.number_format = 'General'
        cell.font = bold
        cell.alignment = Alignment(horizontal='center')
        cell.border = Border(left=thin, top=thin, bottom=thin)
        ws.cell(row, c + 1).border = Border(right=thin, top=thin, bottom=thin)
        ws.merge_cells(start_row=row, start_column=c, end_row=row, end_column=c + 1)
        if any(abs(a.dilution - 1) > 1e-12 for a in project.assignments.values() if a.role == 'Sample' and a.report):
            varied = True
    row += 1
    if own_limits:
        # The limit of each sample, for the elements without one limit for all samples (for example when
        # the results of one element come from different dilutions: 0.298 and 29.84 mg/kg).
        row += 1
        head = ws.cell(row, 2, 'LOQ of each sample :')
        head.font, head.border = bold, box
        head.alignment = Alignment(horizontal='right')
        for el, c in own_limits:
            hc = ws.cell(row, c, f'{el} ({core.report_unit(project.settings)})')
            hc.font, hc.alignment = bold, Alignment(horizontal='center')
            hc.border = Border(left=thin, top=thin, bottom=thin)
            ws.cell(row, c + 1).border = Border(right=thin, top=thin, bottom=thin)
            ws.merge_cells(start_row=row, start_column=c, end_row=row, end_column=c + 1)
        row += 1
        for key in order:
            nc = ws.cell(row, 2, key[1])
            nc.font, nc.border = font, box
            nc.alignment = Alignment(horizontal='right')
            for el, c in own_limits:
                r = by_sample[key].get(el)
                if r is not None and r.dl is not None and 'BLOCKED' not in r.flags:
                    text = core.format_sample_limit(r.dl, uf_report)
                    vc = ws.cell(row, c, float(text))
                    vc.number_format = _num_format(len(text.split('.')[1]) if '.' in text else 0)
                else:
                    vc = ws.cell(row, c, core.NO_SD)
                vc.font, vc.alignment = font, Alignment(horizontal='center')
                vc.border = Border(left=thin, top=thin, bottom=thin)
                ws.cell(row, c + 1).border = Border(right=thin, top=thin, bottom=thin)
                ws.merge_cells(start_row=row, start_column=c, end_row=row, end_column=c + 1)
            row += 1
    lines = ['; '.join(f'{k} : {LIMIT_MEANING.get(k, k)}' for k in sorted({r.limit_kind or 'DL' for r in analysis.results}))]
    first = []                # written in bold before the other lines (V8, V13)
    if project.demo:
        first.append('DEMO: invented data, not real measurements.')
    if ((project.automatic_run or {}).get('last_check') or {}).get('review_only'):
        first.append('FOR REVIEW ONLY: the CSV and PDF exports of this run did not agree; resolve this before reporting.')
    off_words = core.standard_off_words(project.settings.correction_model)
    if not colour:
        shown_marks = {m for r in analysis.results for m in core.mark_symbols(r).strip()}
        other_marks = '  '.join(text for sym, text in (
            ('\u2191', '\u2191 after a value: above the highest standard (extrapolated).'),
            ('\u2020', f'\u2020 after a value: {off_words}.'),
            ('\u2021', f'\u2021 after a value: {core.BLANK_OFF_WORDS}.')) if sym in shown_marks)
        if other_marks:
            lines.append(other_marks)
        if any(isinstance(r.report_sd, float) for r in analysis.results):
            lines.append('SD is the spread of the replicate readings of one solution. It is not the total uncertainty of the result.')
        # black and white: only the limit meaning and, for solids, how the mg/kg limit of each sample is calculated
        if solid and project.settings.limit_policy == 'sample_specific':
            if any(v is not None for v in common.values()):
                lines.append('The mg/kg limit of each sample = LOQ (mg/L) × final volume (mL) ÷ mass (g) × dilution. '
                             'The limit shown is the average of the samples\' limits, rounded up; a result below it is shown '
                             'as "< limit". A result below its own sample\'s limit is shown as "<" that limit.')
            own = sorted(el for el, v in common.items() if v is None)
            if own:
                lines.append(f'{", ".join(own)}: the samples\' limits differ too much (highest more than '
                             f'{COMMON_LIMIT_SPREAD:g} × lowest), so each sample\'s own limit is listed under the table.')
            if not any(v is not None for v in common.values()):
                lines.append('The mg/kg limit of each sample = LOQ (mg/L) × final volume (mL) ÷ mass (g) × dilution; '
                             'a result below it is shown as "< limit".')
    else:
        if varied and project.settings.dilution_limit_policy == 'scale_with_dilution':
            lines.append('Limits shown are for the undiluted solution/method; a diluted sample\'s "<" value includes its dilution factor.')
        if solid:
            basis = 'dry mass' if project.settings.reporting_basis == 'dry' else 'as-weighed mass'
            lines.append(f'mg/kg results use the {basis}, the final solution volume and any additional dilution.')
            if project.settings.limit_policy == 'sample_specific':
                lines.append('The mg/kg limit of each sample = LOQ (mg/L) × final volume (mL) ÷ mass (g) × dilution; '
                             'a result below it is shown as "< limit".')
        lines.append('SD (stdev.) is the corrected within-measurement replicate SD, not a combined measurement uncertainty.')
        lines.append('\u2191 after a value: above the highest standard (extrapolated; dilute and measure again).  '
                     f'\u2020 after a value: {off_words}.  '
                     + (f'\u2021 after a value: {core.BLANK_OFF_WORDS}.  ' if project.settings.correction_model == 'instrument' else '')
                     + 'These marks are information; see the Remarks.')
    lines.extend(dilution_lines(analysis))
    if project.settings.correction_model == 'instrument':
        lines.append('These are the instrument\'s own results. They are not corrected with the blanks and standards measured with '
                     'the samples; those were only checked.')
    else:
        lines.append('The results are corrected with the blanks and standards measured with the samples.')
    windows = (project.extra_fields or {}).get(spectra.SPECTRAL_KEY) or {}
    used = sorted(c for c in windows if any(r.channel == c for r in analysis.results))
    if used and colour:         # the review workbook only; the report holds only the results
        lines.append(f'{", ".join(used)}: worked out again from the instrument\'s spectra with the analyst\'s integration '
                     'window and a calibration line refitted on the same standards (not the instrument\'s own values).')
    if not colour:
        lines.append(f'How to cite Plasmatti: {core.APP_CITATION_TEXT}')
    for text in first:
        ws.cell(row, 2, text).font = bold
        row += 1
    for text in lines:
        ws.cell(row, 2, text).font = font
        row += 1
    if colour:
        row += 1
        _colour_key(ws, row, 2)
    ws.column_dimensions['A'].width = 3
    ws.column_dimensions['B'].width = max(22 if own_limits else 16, min(40, max((len(str(k[1])) for k in order), default=10) + 4))
    if weight_col:
        ws.column_dimensions[get_column_letter(weight_col)].width = 9
    for _, _, c in positions:
        for k in (0, 1):
            ws.column_dimensions[get_column_letter(c + k)].width = max(8.7, widths[c + k] + 2)
    if colour:
        ws.column_dimensions[get_column_letter(remarks_col)].width = 60
    ws.freeze_panes = 'C4'
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    if not colour:
        # the researcher's report is one sheet; the notes are in the review file and the detailed files
        _literal_strings(wb)
        save_workbook(wb, path)
        return
    # Notes sheet
    notes = wb.create_sheet('Notes')
    notes.append(['Field', 'Value'])
    st = project.settings
    info = [
        ('Run / project', st.project), ('Requester', st.requester),
        ('ICP-OES method', ((core.method_name(st) or 'not named in the file names')
                            + ' (preference order and limits: ' + _first_lower(core.limit_table_words(project)) + ')'
                            if (project.method_recognition or {}).get('status') == 'MASTER'
                            else methods.describe_method(st.method, methods.load_library())) if st.method else ''),
        ('Sample type', st.sample_type + (f' ({st.sample_type_source})' if st.sample_type_source else ' (NOT CONFIRMED)')),
        ('Reporting basis', 'dry mass' if solid and st.reporting_basis == 'dry' else ('as-weighed' if solid else 'solution')),
        ('Generated', datetime.now(timezone.utc).isoformat(timespec='seconds') + ' (UTC)'),
        ('Software', f'{core.APP_NAME} {core.APP_VERSION}; review the results before they are reported'),
        ('Run identification', ident_summary),
        ('Standard correction', core.CORRECTION_MODELS.get(st.correction_model, st.correction_model)),
        ('Outlying replicates', core.REPLICATE_RULES.get(st.replicate_rule, st.replicate_rule)
         + ('' if st.auto_filter else ' (switched off)')),
        ('Choosing the wavelength', core.channel_score_words(project, analysis)),
        ('Preference and limits from', core.limit_table_words(project)),
        ('How to cite Plasmatti', core.APP_CITATION_TEXT),
    ]
    if prep_status is not None and not prep_status.get('ready'):
        info.append(('PREPARATION NOT CONFIRMED', '; '.join(i['message'] for i in prep_status['items'])))
    last = (project.automatic_run or {}).get('last_check', {})
    if last.get('review_only'):
        info.append(('REVIEW ONLY', 'A discrepancy between the CSV and PDF exports was acknowledged; resolve it before reporting.'))
    for note in project.method_notes:
        if note.startswith('Method limits file column'):
            info.append(('Method limit answered by the analyst', note))
    info.append(('Source cross-checks', source_check_text(project)))
    pass
    for note in project.source_warnings or []:
        if note.startswith(importers.BASIS_NOTE_START):
            info.append(('DILUTION CHECK NOT POSSIBLE', note[len(importers.BASIS_NOTE_START):]))
    low_only = sorted({r.element for r in analysis.results
                       if any(n.startswith('Only the ') and 'standard was usable' in n for n in r.notes)})
    if low_only:
        info.append(('Only the low standard usable', ', '.join(low_only) + ': the instrument gave no value for the higher '
                     'standard on any wavelength; results above the low standard are extrapolated (marked).'))
    above = defaultdict(int)
    for r in analysis.results:
        if any(n.startswith('Above the highest standard') for n in r.notes):
            above[r.element] += 1
    if above:
        info.append(('Above the highest standard (extrapolated; dilute and measure again)',
                     ', '.join(f'{el}: {n} result{"" if n == 1 else "s"}' for el, n in sorted(above.items()))))
    checks = getattr(analysis, 'standard_checks', None) or []
    if checks:
        info.append((f'Standards more than {core.STANDARD_CHECK_TOLERANCE:.0%} from their nominal value',
                     ' '.join(core.standard_check_text(c) for c in checks)
                     + (' The results may be biased; please review.' if st.correction_model == 'instrument' else
                        ' Results corrected with these standards may be biased; please review.')))
    for k, v in info:
        notes.append([k, v])
    notes.append([])
    notes.append(['Results needing attention', ''])
    flagged = [r for r in analysis.results if r.category in ('attention', 'blocked')]
    if not flagged:
        notes.append(['None', 'No high RSD, missing limit, blocked calculation or other attention flag.'])
    for label, text in grouped_attention(flagged):
        notes.append([label, text])
    for c in notes[1]:
        _style_header(c)
    notes.column_dimensions['A'].width = 34
    notes.column_dimensions['B'].width = 110
    _literal_strings(wb)
    save_workbook(wb, path)


def source_check_text(project):
    """One line per optional source that was compared with the primary replicates."""
    lines = []
    for item in (project.source_comparison or {}).get('comparisons', []):
        name = item.get('secondary', '')
        if item.get('ignored'):
            lines.append(f'{name}: not used ({item["ignored"]})')
        elif item.get('failed'):
            lines.append(f'{name}: comparison FAILED ({item["failed"]})')
        elif item.get('kind') == 'summary':
            n = item.get('counts', {}).get('summary_statistics', 0)
            lines.append(f'{name} (AVG+STDEV, cross-check only, no value taken from it): {item.get("overlap", 0)} records compared; ' +
                         ('mean/SD/RSD agree' if not n else f'{n} DIFFERING values'))
        else:
            diff = sum(item.get('counts', {}).values())
            lines.append(f'{name} (PDF): {item.get("overlap", 0)} records compared; ' +
                         ('all categories agree' if not diff else f'{diff} discrepancies'))
    return '; '.join(lines) if lines else 'none (replicate source only)'


def grouped_attention(flagged, limit=12, show=4):
    """(label, text) rows for the Notes sheet: one row per result when there are few,
    otherwise one row per element and status with the affected samples named."""
    if len(flagged) <= limit:
        return [(f'{r.report_name} - {r.element}', f'{core.CATEGORY_LABELS[r.category]}: {r.status}. ' +
                 ('; '.join(r.notes[-2:]) if r.category == 'blocked' else '')) for r in flagged]
    groups = {}
    for r in flagged:
        groups.setdefault((r.element, r.category, r.status), []).append(r.report_name)
    rows = []
    for (element, category, status), names in sorted(groups.items()):
        extra = f' and {len(names) - show} more' if len(names) > show else ''
        rows.append((element, f'{core.CATEGORY_LABELS[category]}: {status} - {len(names)} result(s): ' +
                     ', '.join(names[:show]) + extra + '. Individual records are in the detailed workbook.'))
    return rows


def _wavelength_sheet(wb, project, analysis):
    """'Wavelength choice': the calibration standards of every wavelength read back on the instrument's own line, best
    first, with a star on the wavelength used. Written only when the file has calibration standards."""
    from openpyxl.styles import Font
    scores = analysis.calibration_scores
    if not scores:
        return
    ws = wb.create_sheet('Wavelength choice')
    levels = sorted({level for x in scores.values() for level, _ in x['standards']})
    ws.append(['Element', 'Wavelength', 'Used'] + [f'{level:g} mg/L reads' for level in levels]
              + ['Average error (%)', 'Chosen by'])
    words = {'calibration': 'calibration standards', 'check': 'check standards', 'analyst': 'analyst', 'none': 'preference order'}
    for element in element_order(project, analysis):
        used = analysis.selected_channels.get(element)
        channels = [c for c, cfg in project.channels.items() if core.split_channel(c)[0] == element and cfg.enabled]
        for c in sorted(channels, key=lambda c: (c not in scores, scores.get(c, {}).get('score', 0), c)):
            back = dict(scores[c]['standards']) if c in scores else {}
            ws.append([element, c, '\u2605' if c == used else ''] + [back.get(level, '-') for level in levels]
                      + [scores[c]['score'] if c in scores else 'no calibration', words.get(analysis.channel_basis.get(element), '') if c == used else ''])
            for k in range(len(levels)):
                ws.cell(ws.max_row, 4 + k).number_format = '0.000'
            ws.cell(ws.max_row, 4 + len(levels)).number_format = '0.00'
            if c == used:
                for cell in ws[ws.max_row]:
                    cell.font = Font(bold=True)


def write_detailed_workbook(project, analysis, path, prep_status=None, ident_summary=''):
    """Write the detailed calculations workbook: every result with its intermediate values, the standards, the
    wavelength scores, the rules and the notes."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    report = wb.active
    report.title = 'Results'
    uf_report = core.unit_choices(project.settings.sample_type)[core.report_unit(project.settings)]
    hdr = ['Sample', 'Element', 'Wavelength / view', 'Result', 'SD', 'Units', 'Status', 'Category', 'Marks']
    report.append(hdr)
    for r in analysis.results:
        concentration, uncertainty, numeric = _quant(r)
        report.append([r.report_name, r.element, r.channel, concentration, uncertainty, r.units, r.status,
                       core.SCREEN_LABELS[core.screen_category(r)], '; '.join(_mark_words(r))])
        for col in (4, 5, 8):
            _paint_result(report.cell(report.max_row, col), r)
        if numeric:
            d = core.display_decimals(concentration, uf_report)
            report.cell(report.max_row, 4).number_format = _num_format(d)
            if isinstance(uncertainty, (float, int)):
                report.cell(report.max_row, 5).number_format = _num_format(d + 1)
    matrix = wb.create_sheet('Sample matrix', 1)
    elements = element_order(project, analysis)
    matrix.append(['Sequence', 'Sample (' + core.report_unit(project.settings) + ')']
                  + [cell for element in elements for cell in (element, element + ' SD')])
    grouped = defaultdict(dict)
    for r in analysis.results:
        grouped[(r.sequence, r.report_name)][r.element] = r
    for (seq, name), values in sorted(grouped.items()):
        row = [seq, name]
        for element in elements:
            result = values.get(element)
            if result:
                v, s, _ = _quant(result)
                row.extend((v, s))
            else:
                row.extend(('-', core.NO_SD))
        matrix.append(row)
        for j, element in enumerate(elements):
            result = values.get(element)
            if result:
                _paint_result(matrix.cell(matrix.max_row, 3 + 2 * j), result)
                _paint_result(matrix.cell(matrix.max_row, 4 + 2 * j), result)
                v, s, numeric = _quant(result)
                if numeric:
                    d = core.display_decimals(v, uf_report)
                    matrix.cell(matrix.max_row, 3 + 2 * j).number_format = _num_format(d)
                    if isinstance(s, (int, float)):
                        matrix.cell(matrix.max_row, 4 + 2 * j).number_format = _num_format(d + 1)
    qc = wb.create_sheet('QC and calculation trail')
    qc_headers = ['Sequence', 'Autosampler pos', 'Sample ID', 'Element', 'Channel', 'Raw mean mg/L',
                  'Blank mg/L', 'Standard level mg/L', 'Standard factor', 'Corrected mean mg/L',
                  'Corrected SD mg/L', 'Dilution', 'Final numeric result', 'Final SD', 'Reporting limit',
                  'Initial raw RSD %', 'Retained raw RSD %', 'N kept', 'Kept replicates', 'Rejected replicates',
                  'Status', 'Notes', 'Limit kind', 'Limit policy', 'Statistics basis', 'Corrected RSD %',
                  'Low-standard candidate mg/L', 'High-standard candidate mg/L', 'Switch threshold mg/L',
                  'Mass used g', 'Final volume mL', 'Solution mg/L (solids)', 'Solution SD mg/L (solids)', 'Category',
                  'Standard correction', 'Calibration slope a', 'Calibration intercept b mg/L',
                  'Concentration in measured solution mg/L', 'Replicate rule', 'Unit']
    qc.append(qc_headers)
    for r in analysis.results:
        qc.append([r.sequence, r.position, r.sample_id, r.element, r.channel,
                   r.original_mean, r.blank, r.standard_level, r.standard_factor,
                   r.corrected_mean_mg_l, r.corrected_sd_mg_l, r.applied_dilution,
                   r.report_value, r.report_sd, r.dl, r.rsd_initial if math.isfinite(r.rsd_initial) else None,
                   r.rsd_final if math.isfinite(r.rsd_final) else None, r.n_kept,
                   ', '.join(map(str, r.kept_indices)), ', '.join(map(str, r.rejected_indices)),
                   r.status, ' '.join(r.notes), r.limit_kind, r.limit_policy, r.statistics_basis, r.corrected_rsd,
                   r.low_candidate_mg_l, r.high_candidate_mg_l, r.regime_threshold_mg_l, r.mass_used_g, r.volume_ml,
                   r.solution_value, r.solution_sd, core.CATEGORY_LABELS.get(r.category, r.category),
                   core.CORRECTION_MODELS.get(r.correction_model, r.correction_model), r.cal_slope, r.cal_intercept,
                   r.solution_mg_l, core.REPLICATE_RULES.get(r.replicate_rule, r.replicate_rule), r.units])
    _wavelength_sheet(wb, project, analysis)
    ranks = wb.create_sheet('Channel selection')
    ranks.append(['Element', 'Channel', 'Mean abs standard difference ' + ('%' if project.settings.channel_score != 'mg_l' else 'mg/L'), 'Preference order',
                  'Selected', 'Solution limit mg/L', 'Stored solid limit mg/kg', 'Limit kind', 'Source table', 'Source SHA256'])
    for ch, cfg in sorted(project.channels.items()):
        ranks.append([core.split_channel(ch)[0], ch, analysis.channel_scores.get(ch), cfg.preference_order,
                      'Yes' if analysis.selected_channels.get(core.split_channel(ch)[0]) == ch else '',
                      cfg.dl_mg_l, cfg.dl_mg_kg, cfg.limit_kind, cfg.limit_source, cfg.limit_source_sha256])
    meta = wb.create_sheet('Run information')
    meta.append(['Field', 'Value'])
    last = (project.automatic_run or {}).get('last_check', {})
    for key, value in [('Application', core.APP_NAME), ('How to cite Plasmatti', core.APP_CITATION_TEXT), ('Run', project.settings.project),
                       ('Demo data', str(project.demo)), ('Sample type', project.settings.sample_type),
                       ('Sample type evidence', project.settings.sample_type_source or 'NOT CONFIRMED'),
                       ('Reporting basis (solids)', project.settings.reporting_basis),
                       ('Requester', project.settings.requester), ('Method', project.settings.method),
                       ('Method recognition', (project.method_recognition or {}).get('status', '')),
                       ('Identification ready', str(last.get('ready', 'not checked'))),
                       ('Identification summary', ident_summary),
                       ('Review-only source discrepancy', str(last.get('review_only', False))),
                       ('Preparation confirmed', str(bool(prep_status and prep_status.get('ready'))))]:
        meta.append([key, value])
    for key in ('statistics_basis', 'limit_policy', 'dilution_limit_policy', 'boundary_policy', 'auto_filter'):
        meta.append([key, str(getattr(project.settings, key))])
    meta.append(['SD definition', 'Corrected within-measurement replicate SD; not combined measurement uncertainty.'])
    meta.append(['IMPORTANT', 'Review the marks, the identification of the measurements and the settings before the results are reported. Export is not validation.'])
    for item in project.source_manifest:
        meta.append(['Source file SHA256 (import snapshot)', f'{item["path"]}: {item["sha256"]}'])
    for event in project.decision_log:
        meta.append(['Recorded decision', json.dumps({k: v for k, v in event.items() if k != 'rows'}, ensure_ascii=False, default=str)])
    for note in project.migration_notes:
        meta.append(['Project migration', note])
    for note in analysis.notes:
        meta.append(['Processing note', note])
    replicates_sheet = wb.create_sheet('Replicate audit')
    replicates_sheet.append(['Sequence', 'Sample', 'Element', 'Analytical channel',
                             'Raw replicate index', 'Raw concentration mg/L', 'Accepted',
                             'Corrected concentration mg/L'])
    for r in analysis.results:
        corrected_lookup = dict(zip(r.kept_indices, r.corrected_replicates_mg_l))
        for idx, raw in enumerate(r.raw_replicates, start=1):
            replicates_sheet.append([r.sequence, r.report_name, r.element, r.channel,
                                     idx, raw, 'Not processed' if 'BLOCKED' in r.flags else ('Yes' if idx in r.kept_indices else 'No'),
                                     corrected_lookup.get(idx)])
    for sheet in wb.worksheets:
        sheet.freeze_panes = 'A2'
        sheet.auto_filter.ref = sheet.dimensions if sheet != meta else None
        sheet.row_dimensions[1].height = 27
        for c in sheet[1]:
            _style_header(c)
            c.alignment = Alignment(vertical='center', wrap_text=True)
        for column in sheet.columns:
            letter = get_column_letter(column[0].column)
            lengths = [len(str(cell.value or '')) for cell in list(column)[:150]]
            sheet.column_dimensions[letter].width = min(max(13, max(lengths, default=10) + 2), 45)
        if sheet.title not in ('Results', 'Sample matrix'):        # those carry the result colours instead
            for i in range(2, sheet.max_row + 1):
                if i % 2 == 0:
                    for cell in sheet[i]:
                        cell.fill = PatternFill('solid', fgColor='F1F5F9')
        if sheet.title == 'QC and calculation trail':
            status_col = 21
            for row_idx in range(2, sheet.max_row + 1):
                status = str(sheet.cell(row_idx, status_col).value or '')
                if core.result_category(status.split(' + ')) in ('attention', 'blocked'):
                    sheet.cell(row_idx, status_col).font = Font(bold=True, color='9A3412')
    _literal_strings(wb)
    save_workbook(wb, path)


def write_results_csv(analysis, path):
    """Write the results to a new CSV file, with the citation as the last row."""
    with open(path, 'x', encoding='utf-8-sig', newline='') as fh:
        writer = csv.writer(fh)
        writer.writerow(['Sample', 'Element', 'Wavelength / view', 'Result', 'SD', 'Units', 'Status', 'Category', 'Marks'])
        for r in analysis.results:
            writer.writerow([_csv_safe(r.report_name), r.element, r.channel, r.reported, r.sd_display, r.units,
                             r.status, r.category, '; '.join(_mark_words(r))])
        # the citation in every output file (G1): a last row after an empty one, so the header row stays the first
        writer.writerow([])
        writer.writerow(['How to cite Plasmatti', core.APP_CITATION_TEXT])


def _clean(item):
    if isinstance(item, float) and not math.isfinite(item):
        return None
    if isinstance(item, dict):
        return {str(k): _clean(v) for k, v in item.items()}
    if isinstance(item, (list, tuple)):
        return [_clean(v) for v in item]
    return item


def write_audit(project, analysis, path, prep_status=None):
    """Write Audit.json: the settings, sources, decisions, assignments and wavelength settings of the run."""
    audit = {
        'app': core.APP_NAME, 'version': core.APP_VERSION, 'citation': core.APP_CITATION_TEXT, 'generated_utc': datetime.now(timezone.utc).isoformat(),
        'demo': project.demo,
        'automatic_run': project.automatic_run,
        'method_recognition': project.method_recognition,
        'method_notes': project.method_notes,
        'standards_recognition': project.standards_recognition,
        'source_comparison': project.source_comparison,
        'preparation_status': prep_status,
        'decision_log': project.decision_log,
        'migration_notes': project.migration_notes,
        'settings': asdict(project.settings),
        'sources': project.source_manifest,
        'assignments': [asdict(a) for a in sorted(project.assignments.values(), key=lambda a: a.sequence)],
        'method': [asdict(s) for s in sorted(project.channels.values(), key=lambda s: s.channel)],
        'input_record_count': len(project.readings),
        'input_notes': [{'sequence': r.sequence, 'channel': r.channel, 'notes': r.import_notes,
                         'summary_source': os.path.basename(r.summary_source)} for r in project.readings if r.import_notes],
        'selected_channels': analysis.selected_channels, 'channel_scores': analysis.channel_scores,
        'channel_basis': analysis.channel_basis, 'calibration_scores': analysis.calibration_scores,
        'warnings': analysis.notes, 'standard_checks': getattr(analysis, 'standard_checks', []),
        'results': [asdict(r) for r in analysis.results],
        'category_counts': {k: sum(r.category == k for r in analysis.results) for k in core.CATEGORY_LABELS},
    }
    with open(path, 'x', encoding='utf-8') as fh:
        json.dump(_clean(audit), fh, indent=2, allow_nan=False, ensure_ascii=False)


def export_analysis(project, analysis, output_folder, extra_files=False) -> Dict[str, str]:
    """Write the outputs into a new, uniquely named folder (one folder, five files). Returns their paths.

    Keys: 'Folder', 'ICP results - review', 'ICP results - report', 'Detailed explanations' (Word), 'Detailed calculations' (= 'Excel'),
    'Project' (= 'Session'). With extra_files=True also 'CSV' (Results.csv) and 'Audit JSON' (Audit.json).
    """
    try:
        import openpyxl  # noqa: F401
    except ImportError as exc:
        raise RuntimeError('Excel export requires openpyxl.') from exc
    pass
    pass
    pass
    prep = preparation.preparation_status(project)
    ident = identification.identification_summary(project)
    folder = unique_output_folder(output_folder, core.run_name(project.settings))
    paths = {'Folder': str(folder), 'ICP results - review': str(folder / 'ICP results - review.xlsx'),
             'ICP results - report': str(folder / 'ICP results - report.xlsx'),
             'Detailed explanations': str(folder / word_report.CALC_DOCX_NAME),
             'Detailed calculations': str(folder / 'Detailed calculations.xlsx'),
             'Project': str(folder / 'Project.plasmati.json')}
    if extra_files:
        paths.update({'CSV': str(folder / 'Results.csv'), 'Audit JSON': str(folder / 'Audit.json')})
    paths['Excel'] = paths['Detailed calculations']         # older name, kept for scripts
    paths['Session'] = paths['Project']
    paths['ICP results'] = paths['ICP results - review']                     # older names, kept for scripts
    paths['ICP results (black and white)'] = paths['ICP results - report']
    write_researcher_workbook(project, analysis, paths['ICP results - review'], prep, ident)
    write_researcher_workbook(project, analysis, paths['ICP results - report'], prep, ident, colour=False)
    word_report.write_calculation_docx(project, analysis, paths['Detailed explanations'])
    write_detailed_workbook(project, analysis, paths['Detailed calculations'], prep, ident)
    history.save_project(project, paths['Project'])
    if extra_files:
        write_results_csv(analysis, paths['CSV'])
        write_audit(project, analysis, paths['Audit JSON'], prep)
    return paths


# Modules that use this one too: imported at the end, so that importing either first works.
from . import word_report  # noqa: E402
