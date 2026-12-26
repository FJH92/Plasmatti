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
from . import wording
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
#         ICP results - review.xlsx     the results for checking in the lab (colored as on the Results page, with remarks)
#         ICP results - report.xlsx     the results for the researcher (no colors, remarks or marks; numbers stored rounded)
#         Detailed explanations.docx    Word report: the formulas, then per element the wavelength choice,
#                                       standards, one worked example and every sample
#         Detailed calculations.xlsx    the same numbers as tables (every replicate, blank, standard, decision)
#         Project.plasmatti.json         the saved project (reopen it with "Open saved project")
#
# Results.csv and Audit.json are written only on request (extra_files=True).
#
# Numeric results stay numeric Excel cells with display formats; below-limit
# results are text such as ``<0.007`` with SD ``n/a``. User-controlled text is
# always written as a literal string (no formula execution).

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
            return core.NOT_CALCULATED, core.NO_SD, False
        if r.solution_reported.startswith('<'):
            return r.solution_reported, core.NO_SD, False
        return r.solution_value, (r.solution_sd if r.solution_sd is not None else core.NO_SD), True
    if 'BLOCKED' in r.flags or r.report_value is None:
        return core.NOT_CALCULATED, core.NO_SD, False
    if any(f.startswith('BELOW_') for f in r.flags):
        return r.reported, core.NO_SD, False
    return r.report_value, (r.report_sd if r.report_sd is not None else core.NO_SD), True


def element_order(project, analysis):
    """The elements of the results in the method's order, then the others alphabetically."""
    present = {r.element for r in analysis.results}
    order = [e for e in (project.method_element_order or []) if e in present]
    return order + sorted(present - set(order))


def _style_header(cell, fill='20334B'):
    from openpyxl.styles import Font, PatternFill, Alignment
    cell.fill = PatternFill('solid', fgColor=fill)
    cell.font = Font(bold=True, color='FFFFFF')
    cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)


def _paint_result(cell, r):
    """The same colors as on the Results page (background and text)."""
    from openpyxl.styles import Font, PatternFill
    bg, fg = core.CATEGORY_COLORS[core.screen_category(r)]
    cell.fill = PatternFill('solid', fgColor=bg.lstrip('#'))
    cell.font = Font(color=fg.lstrip('#'), bold=core.screen_category(r) in ('attention', 'blocked'))


def _color_key(ws, row, col, has_limits=True):
    """One row: "Colors:" and the four groups in their own colors (as the filter buttons on the screen)."""
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    ws.cell(row, col, 'Colors:').font = Font(name='Arial', size=10, bold=True)
    c = col + 1
    edge = Side(style='thin', color='CBD5E1')
    for key in ('ok', 'below_limit', 'attention', 'blocked') if has_limits else ('ok', 'attention', 'blocked'):
        bg, fg = core.CATEGORY_COLORS[key]
        span = 3 if key == 'attention' else 2
        ws.merge_cells(start_row=row, start_column=c, end_row=row, end_column=c + span - 1)
        for k in range(span):
            part = ws.cell(row, c + k)
            part.fill = PatternFill('solid', fgColor=bg.lstrip('#'))
            part.border = Border(top=edge, bottom=edge, left=edge if k == 0 else None,
                                 right=edge if k == span - 1 else None)
        cell = ws.cell(row, c, wording.group_label(key, has_limits))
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


def _remarks(results):
    """The remarks for one sample: "Na: Above the highest standard. Dilute and measure again." """
    return ' '.join(f'{r.element}: {wording.remark(r)}' for r in results if wording.remark(r))


def write_researcher_workbook(project, analysis, path, prep_status=None, ident_summary='', color=True):
    """The results for the researcher in a report layout (Arial 10; per element a box with
    the element, the unit and avg. | stdev.; thin borders round every value; the limit row and its meaning
    under the table). color=False writes the same workbook in black and white."""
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
    kinds = {wording.limit_kind(r.limit_kind or 'LOQ') for r in analysis.results if r.dl is not None}
    kind = kinds.pop() if len(kinds) == 1 else 'Limit'
    thin, medium = Side(style='thin'), Side(style='medium')
    font = Font(name='Arial', size=10)
    bold = Font(name='Arial', size=10, bold=True)
    col = 2
    weight_col = None
    if solid:
        col += 1
        weight_col = col
    blocks = [('solution', 'mg/L')] if solid and color else []   # the researcher's report: mg/kg only
    blocks.append(('main', core.report_unit(project.settings)))
    common = common_solid_limits(project, analysis) if not color else {}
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
            ws.cell(3, col, 'Result')
            ws.cell(3, col + 1, 'SD')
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
        # the column with the mass has a thick line on both sides, from the top to the limit row
        ws.cell(2, weight_col, 'Mass')
        ws.cell(3, weight_col, '(g)')
        ws.cell(1, weight_col).border = Border(left=medium, right=medium, top=thin)
        ws.cell(2, weight_col).border = Border(left=medium, right=medium)
        ws.cell(3, weight_col).border = Border(left=medium, right=medium, bottom=thin)
    for _, _, c in positions:
        # element and unit: one thin box over Result and SD; Result and SD in thin boxes below
        ws.cell(1, c).border = Border(left=thin, top=thin)
        ws.cell(1, c + 1).border = Border(right=thin, top=thin)
        ws.cell(2, c).border = Border(left=thin)
        ws.cell(2, c + 1).border = Border(right=thin)
        for k in (0, 1):
            ws.cell(3, c + k).border = Border(left=thin, right=thin, top=thin, bottom=thin)
    if color:
        ws.cell(3, remarks_col, 'Remarks').font = bold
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
            if numeric and not color:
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
                if color:
                    _paint_result(cell, r)
                    cell.font = Font(name='Arial', size=10, color=cell.font.color, bold=cell.font.bold)
                else:
                    cell.font = font
        if color:
            rem = ws.cell(row, remarks_col, _remarks(results.values()))
            rem.font = font
        row += 1
    # Limit row
    lim = ws.cell(row, 2, kind)
    lim.font, lim.border = bold, box
    lim.alignment = Alignment(horizontal='right')
    if weight_col:
        wc = ws.cell(row, weight_col)
        wc.font, wc.border = bold, Border(left=medium, right=medium, top=thin, bottom=thin)
        wc.alignment = Alignment(horizontal='center')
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
        elif solid:
            base = None
        else:
            ch = analysis.selected_channels.get(el) or (rs[0].channel if rs else '')
            # calibrated with solid standards: the limit in the solid (mg/kg), as each result uses
            calibrated_solid = project.settings.sample_type == core.SOLID_CALIBRATED
            base = ((project.channels[ch].dl_mg_kg if calibrated_solid else project.channels[ch].dl_mg_l)
                    if ch in project.channels else None)
        if base is not None and block != 'solution' and not (solid and common.get(el) is not None):
            base = float(f'{base * uf_report:.12g}')   # the limit in the unit of this block (0.01 mg/L = 10 µg/L)
        each = (base is None and solid and block == 'main' and project.settings.limit_policy == 'sample_specific'
                and any(r.dl is not None for r in rs))
        if each:
            own_limits.append((el, c))
        cell = ws.cell(row, c, base if base is not None else ('see below' if each else 'No limit'))
        if base is not None:
            cell.number_format = 'General'
        cell.font = bold
        cell.alignment = Alignment(horizontal='center')
        cell.border = Border(left=thin, top=thin, bottom=thin)
        ws.cell(row, c + 1).border = Border(right=thin, top=thin, bottom=thin)
        ws.merge_cells(start_row=row, start_column=c, end_row=row, end_column=c + 1)
    row += 1
    if own_limits:
        # The limit of each sample, for the elements without one limit for all samples (for example when
        # the results of one element come from different dilutions: 0.298 and 29.84 mg/kg).
        row += 1
        head = ws.cell(row, 2, f'{kind} of each sample')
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
    first = wording.first_lines(project)                # in bold before the other lines
    lines = wording.table_lines(project, analysis, one_limit=any(v is not None for v in common.values()),
                                own_limits=bool(own_limits))
    for text in first:
        ws.cell(row, 2, text).font = bold
        row += 1
    for text in lines:
        ws.cell(row, 2, text).font = font
        row += 1
    if color:
        row += 1
        _color_key(ws, row, 2, wording.has_limits(analysis))
    ws.column_dimensions['A'].width = 3
    ws.column_dimensions['B'].width = max(22 if own_limits else 16, min(40, max((len(str(k[1])) for k in order), default=10) + 4))
    if weight_col:
        ws.column_dimensions[get_column_letter(weight_col)].width = 9
    for _, _, c in positions:
        for k in (0, 1):
            ws.column_dimensions[get_column_letter(c + k)].width = max(8.7, widths[c + k] + 2)
    if color:
        ws.column_dimensions[get_column_letter(remarks_col)].width = 60
    ws.freeze_panes = 'C4'
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    if not color:
        # the researcher's report is one sheet; the notes are in the review file and the detailed files
        _literal_strings(wb)
        save_workbook(wb, path)
        return
    _notes_sheet(wb, project, analysis)
    _literal_strings(wb)
    save_workbook(wb, path)


def _table(ws, rows, title=None, bold_first=True):
    """Write rows below what the sheet already holds; `title` (a list of cells) gets the header style."""
    from openpyxl.styles import Alignment, Font
    if title:
        ws.append(title)
        for c in ws[ws.max_row]:
            _style_header(c)
            c.alignment = Alignment(horizontal='left', vertical='center')
    for r in rows:
        ws.append(list(r))
        for n, c in enumerate(ws[ws.max_row]):
            c.alignment = Alignment(vertical='top', wrap_text=True)
            if n == 0 and bold_first:
                c.font = Font(bold=True)


def _notes_sheet(wb, project, analysis):
    """The sheet "Notes" of the review workbook: how the results were calculated, and which results to check."""
    ws = wb.create_sheet('Notes')
    rows = wording.session_rows(project, analysis) + wording.rule_rows(project, analysis)
    rows.append(('Changes by hand', '\n'.join(wording.changes_by_hand(project, analysis))))
    rows.append(('How to cite Plasmatti', core.APP_CITATION_TEXT))
    _table(ws, [(text, '') for text in wording.first_lines(project)] + rows, ['Notes', ''])
    ws.append([])
    _table(ws, wording.results_to_check(analysis) or [('None', 'There are no results to check.')], ['Results to check', ''])
    ws.column_dimensions['A'].width = 40
    ws.column_dimensions['B'].width = 110


def _wavelength_sheet(wb, project, analysis):
    """"Wavelengths": the average error of the standards at each wavelength, which one is used, and why."""
    from openpyxl.styles import Font
    st = project.settings
    calibrated = st.sample_type == core.SOLID_CALIBRATED
    ws = wb.create_sheet('Wavelengths')
    on_calibration = 'calibration' in analysis.channel_basis.values()
    unit = 'mg/L' if st.channel_score == 'mg_l' else '%'
    text = 'Plasmatti calculated the average error of the standards at each wavelength. '
    text += ('The calibration standards of the instrument were used.' if on_calibration else 'The standards measured with the samples were used.')
    others = sorted(el for el, b in analysis.channel_basis.items() if on_calibration and b == 'check')
    if others:
        text += f' For {wording.names(others)}, the standards measured with the samples were used.'
    ws.append([text])
    levels = sorted({level for x in analysis.calibration_scores.values() for level, _ in x['standards']}) if on_calibration else []
    kinds = {wording.limit_kind(c.limit_kind) for c in project.channels.values() if c.dl_mg_l is not None}
    limit = (kinds.pop() if len(kinds) == 1 else 'Limit') + (' (mg/kg)' if calibrated else ' (mg/L)')
    priorities = any(c.preference_order is not None for c in project.channels.values())
    ws.append(['Element', 'Wavelength', 'Used', f'Average error ({unit})', 'Why', limit] + (['Priority'] if priorities else [])
              + [f'Standard {level:g} mg/L' for level in levels])
    for element in element_order(project, analysis):
        channels = [(c, cfg) for c, cfg in project.channels.items() if core.split_channel(c)[0] == element]
        used = analysis.selected_channels.get(element)
        for c, cfg in sorted(channels, key=lambda x: (x[0] != used, x[0])):
            back = dict((analysis.calibration_scores.get(c) or {}).get('standards') or [])
            ws.append([element, c, '\u2713' if c == used else '', wording.wavelength_error(project, analysis, element, c),
                       wording.why_wavelength(project, analysis, element, c), cfg.dl_mg_kg if calibrated else cfg.dl_mg_l]
                      + ([cfg.preference_order] if priorities else []) + [back.get(level) for level in levels])
            ws.cell(ws.max_row, 4).number_format = '0.00' if unit == '%' else '0.0000'
            for k in range(len(levels)):
                ws.cell(ws.max_row, 7 + priorities + k).number_format = '0.000'
            if c == used:
                for cell in ws[ws.max_row]:
                    cell.font = Font(bold=True)


def calculation_columns(project, analysis):
    """The columns of the sheet "Calculation steps" in the order of the calculation: [(title, function of a result)]. Only
    the columns that this session needs."""
    st = project.settings
    book = core._reading_lookup(project.readings)
    solid = st.sample_type == 'Solid'
    unit = core.report_unit(st)
    results = analysis.results

    def used_mean(r):
        reading = book.get((r.sequence, r.channel))
        if 'BLOCKED' in r.flags or reading is None:
            return None
        if r.rejected_indices:
            kept = [reading.replicates[i - 1] for i in r.kept_indices]
            return sum(kept) / len(kept)
        return r.original_mean if math.isfinite(r.original_mean) else None

    def number(x):
        return x if isinstance(x, (int, float)) and math.isfinite(x) else None
    drift = any(any(n.startswith(core.DRIFT_NOTE_START) for n in r.notes) for r in results)
    line = any(r.cal_slope is not None for r in results)
    one = any(r.cal_slope is None and r.standard_factor is not None for r in results) and not drift
    cols = [('Measurement', lambda r: r.sequence), ('Sample', lambda r: r.report_name), ('Element', lambda r: r.element),
            ('Wavelength', lambda r: r.channel),
            ('Replicates removed', lambda r: ', '.join(map(str, r.rejected_indices))),
            ('Mean of the replicates used (mg/L)', used_mean),
            ('RSD (%)', lambda r: number(r.rsd_final))]
    if st.correction_model != 'instrument':
        cols.append(('Sample blank (mg/L)', lambda r: r.blank))
    if line:
        cols += [('Intercept (mg/L)', lambda r: r.cal_intercept), ('Slope', lambda r: r.cal_slope)]
    if one or (drift and st.correction_model != 'instrument'):
        if one:
            cols.append(('Standard (mg/L)', lambda r: r.standard_level if r.cal_slope is None else None))
        cols.append(('Correction factor', lambda r: r.standard_factor if r.cal_slope is None else None))
    cols += [('Measured solution (mg/L)', lambda r: r.solution_mg_l if r.solution_mg_l is not None else r.corrected_mean_mg_l),
             ('Dilution factor', lambda r: r.applied_dilution)]
    if solid:
        cols += [('Final volume (mL)', lambda r: r.volume_ml), ('Mass (g)', lambda r: r.mass_used_g)]
    cols += [(f'Result ({unit})', lambda r: r.report_value if 'BLOCKED' not in r.flags else None),
             ('SD', lambda r: r.report_sd if 'BLOCKED' not in r.flags else None), ('Limit', lambda r: r.dl),
             ('Status', lambda r: wording.status_text(r) if 'BLOCKED' not in r.flags else f'Not calculated. {wording.reason_text(r)}')]
    return cols


def calculation_formula(project, analysis):
    """The line above the sheet "Calculation steps"."""
    st = project.settings
    titles = [t for t, _ in calculation_columns(project, analysis)]
    if st.correction_model == 'instrument':
        text = 'Measured solution = mean.'
    elif 'Slope' in titles:
        text = 'Measured solution = (mean \u2212 sample blank \u2212 intercept) / slope.'
    elif 'Standard (mg/L)' in titles:
        text = 'Measured solution = (mean \u2212 sample blank) / correction factor.'
    else:
        text = 'Measured solution = mean / correction factor \u2212 sample blank.'
    text += ' Result = measured solution \u00d7 dilution factor' + (' \u00d7 final volume / mass.' if st.sample_type == 'Solid' else '.')
    factor = core.unit_choices(st.sample_type)[core.report_unit(st)]
    if factor != 1:
        text += f' The result in {core.report_unit(st)} is this value \u00d7 {factor:g}.'
    return text


def write_detailed_workbook(project, analysis, path, prep_status=None, ident_summary=''):
    """Write the workbook with all numbers of the calculation: the results, every step of each calculation, the
    wavelengths, the replicates, and the information about the session."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    unit = core.report_unit(project.settings)
    uf_report = core.unit_choices(project.settings.sample_type)[unit]
    results = wb.active
    results.title = 'Results'
    results.append(['Sample', 'Element', 'Wavelength', 'Result', 'SD', 'Unit', 'Status'])

    def paint(cell, r):
        _paint_result(cell, r)

    def put(ws, row, col, r):
        """The result and its SD in two cells, with the decimals of the report."""
        value, sd, numeric = _quant(r)
        cells = ws.cell(row, col, value), ws.cell(row, col + 1, sd)
        for cell in cells:
            paint(cell, r)
            cell.alignment = Alignment(horizontal='right')
        if numeric:
            d = core.display_decimals(value, uf_report)
            cells[0].number_format = _num_format(d)
            if isinstance(sd, (float, int)):
                cells[1].number_format = _num_format(d + 1)
    for r in analysis.results:
        results.append([r.report_name, r.element, r.channel, None, None, r.units, wording.status_text(r)])
        put(results, results.max_row, 4, r)
    matrix = wb.create_sheet('Results by sample')
    elements = element_order(project, analysis)
    matrix.append(['Measurement', 'Sample'] + [cell for el in elements for cell in (f'{el} ({unit})', f'SD of {el}')])
    order, by_sample = report_rows(analysis)
    for key in order:
        matrix.append(list(key))
        for j, el in enumerate(elements):
            r = by_sample[key].get(el)
            if r is not None:
                put(matrix, matrix.max_row, 3 + 2 * j, r)
    steps = wb.create_sheet('Calculation steps')
    steps.append([calculation_formula(project, analysis)])
    columns = calculation_columns(project, analysis)
    steps.append([title for title, _ in columns])
    for r in analysis.results:
        steps.append([f(r) for _, f in columns])
    _wavelength_sheet(wb, project, analysis)
    reps = wb.create_sheet('Replicates')
    reps.append(['Measurement', 'Sample', 'Element', 'Wavelength', 'Replicate', 'Measured (mg/L)', 'Used', 'Reason', 'Corrected (mg/L)'])
    test = core.replicate_test_name(project.settings.replicate_rule)
    for r in analysis.results:
        corrected = dict(zip(r.kept_indices, r.corrected_replicates_mg_l))
        a = project.assignments.get(r.sequence)
        by_hand = (getattr(a, 'replicate_exclusions', None) or {}).get(r.channel) or {}
        for idx, raw in enumerate(r.raw_replicates, start=1):
            blocked, used = 'BLOCKED' in r.flags, idx in r.kept_indices
            why = ('' if used or blocked else f'Removed by hand: {by_hand.get("reason", "")}'.rstrip(': ') if by_hand.get('replicates') else test)
            reps.append([r.sequence, r.report_name, r.element, r.channel, idx, raw,
                         'Not calculated' if blocked else 'Yes' if used else 'No', why, corrected.get(idx)])
    info = wb.create_sheet('Information')
    rows = wording.session_rows(project, analysis) + wording.rule_rows(project, analysis)
    rows.append(('Changes by hand', '\n'.join(wording.changes_by_hand(project, analysis))))
    rows.append(('How to cite Plasmatti', core.APP_CITATION_TEXT))
    _table(info, [(text, '') for text in wording.first_lines(project)] + rows, ['About this session', ''])
    if project.source_manifest:
        info.append([])
        _table(info, [(Path(item['path']).name, item['sha256']) for item in project.source_manifest], ['Files', 'Checksum (SHA-256)'])
        _table(info, [('', 'The checksum shows that a file has not been changed.')])
    info.append([])
    _table(info, wording.history(project), ['History', 'What was decided'], bold_first=False)
    notes = wording.note_sentences(analysis)
    if notes:
        info.append([])
        _table(info, [('', n) for n in notes], ['Other notes', ''])
    info.column_dimensions['A'].width = 40
    info.column_dimensions['B'].width = 110
    for sheet in wb.worksheets:
        if sheet is info:
            continue
        head = 2 if sheet.title in ('Calculation steps', 'Wavelengths') else 1       # a line of text stands above the table
        sheet.freeze_panes = f'A{head + 1}'
        last = get_column_letter(sheet.max_column)
        sheet.auto_filter.ref = f'A{head}:{last}{sheet.max_row}'
        sheet.row_dimensions[head].height = 30
        for c in sheet[head]:
            _style_header(c)
            c.alignment = Alignment(vertical='center', wrap_text=True)
        for column in sheet.iter_cols(min_row=head):
            texts = []
            for cell in list(column)[1:200]:
                v = cell.value
                texts.append(len(f'{v:.6g}' if isinstance(v, float) else str(v if v is not None else '')))
            longest_word = max((len(w) for w in str(column[0].value or '').split()), default=6)
            sheet.column_dimensions[get_column_letter(column[0].column)].width = min(max(longest_word + 4, 9, max(texts, default=8) + 2), 70)
        if head == 2:
            sheet['A1'].font = Font(italic=True)
    _literal_strings(wb)
    save_workbook(wb, path)


def write_results_csv(analysis, path):
    """Write the results to a new CSV file, with the citation as the last row."""
    with open(path, 'x', encoding='utf-8-sig', newline='') as fh:
        writer = csv.writer(fh)
        writer.writerow(['Sample', 'Element', 'Wavelength', 'Result', 'SD', 'Unit', 'Status'])
        for r in analysis.results:
            writer.writerow([_csv_safe(r.report_name), r.element, r.channel, r.reported, r.sd_display, r.units, wording.status_text(r)])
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
             'Project': str(folder / 'Project.plasmatti.json')}
    if extra_files:
        paths.update({'CSV': str(folder / 'Results.csv'), 'Audit JSON': str(folder / 'Audit.json')})
    paths['Excel'] = paths['Detailed calculations']         # older name, kept for scripts
    paths['Session'] = paths['Project']
    paths['ICP results'] = paths['ICP results - review']                     # older names, kept for scripts
    paths['ICP results (black and white)'] = paths['ICP results - report']
    write_researcher_workbook(project, analysis, paths['ICP results - review'], prep, ident)
    write_researcher_workbook(project, analysis, paths['ICP results - report'], prep, ident, color=False)
    word_report.write_calculation_docx(project, analysis, paths['Detailed explanations'])
    write_detailed_workbook(project, analysis, paths['Detailed calculations'], prep, ident)
    history.save_project(project, paths['Project'])
    if extra_files:
        write_results_csv(analysis, paths['CSV'])
        write_audit(project, analysis, paths['Audit JSON'], prep)
    return paths


# Modules that use this one too: imported at the end, so that importing either first works.
from . import word_report  # noqa: E402
