"""The detailed explanations as a Word document (written with the standard library)."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from datetime import timezone
from pathlib import Path
import re

from . import core
from . import wording
from . import explanations


# --------------------------------------------------------------------------
# Calculations explained as a Word file (.docx, written with the standard library)
# --------------------------------------------------------------------------

CALC_DOCX_NAME = 'Detailed explanations.docx'

_DX_W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
_DX_M = 'http://schemas.openxmlformats.org/officeDocument/2006/math'
_DX_R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
_DX_PAGE_W, _DX_PAGE_H, _DX_MARGIN = 16838, 11906, 720      # A4 landscape, 1.27 cm margins (twips)
_DX_TEXT_W = _DX_PAGE_W - 2 * _DX_MARGIN
_DX_HEAD_FILL, _DX_ATTENTION, _DX_BLOCKED, _DX_CHOSEN = '20334B', 'FCE4D6', 'E7E6E6', 'E2EFDA'


def _dx_esc(text):
    text = '' if text is None else str(text)
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', text)
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')


class _DxRaw(str):
    """Ready-made run XML (a plain str is escaped and wrapped in a run)."""


def _dx_run(text, bold=False, italic=False, strike=False, color=None, size=None, font=None, vert=None):
    props = []
    if font:
        props.append(f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:cs="{font}"/>')
    if bold:
        props.append('<w:b/>')
    if italic:
        props.append('<w:i/>')
    if strike:
        props.append('<w:strike/>')
    if color:
        props.append(f'<w:color w:val="{color}"/>')
    if size:
        props.append(f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')
    if vert:
        props.append(f'<w:vertAlign w:val="{vert}"/>')
    rpr = f'<w:rPr>{"".join(props)}</w:rPr>' if props else ''
    return _DxRaw(f'<w:r>{rpr}<w:t xml:space="preserve">{_dx_esc(text)}</w:t></w:r>')


def _dx_runs(content):
    if content is None:
        return ''
    if isinstance(content, _DxRaw):
        return str(content)
    if isinstance(content, (list, tuple)):
        return ''.join(_dx_runs(c) for c in content)
    return str(_dx_run(content))


def _dx_link(anchor, text):
    return _DxRaw(f'<w:hyperlink w:anchor="{anchor}" w:history="1"><w:r><w:rPr><w:rStyle w:val="Hyperlink"/></w:rPr>'
                  f'<w:t xml:space="preserve">{_dx_esc(text)}</w:t></w:r></w:hyperlink>')


class _DxDoc:
    def __init__(self):
        self.body = []
        self._bookmark = 0

    def bookmark(self, name, content):
        self._bookmark += 1
        i = self._bookmark
        return _DxRaw(f'<w:bookmarkStart w:id="{i}" w:name="{name}"/>{_dx_runs(content)}<w:bookmarkEnd w:id="{i}"/>')

    def para(self, content='', style=None, align=None, page_break=False, keep_next=False, indent=None, after=None):
        ppr = []
        if style:
            ppr.append(f'<w:pStyle w:val="{style}"/>')
        if keep_next:
            ppr.append('<w:keepNext/>')
        if page_break:
            ppr.append('<w:pageBreakBefore/>')
        if after is not None:
            ppr.append(f'<w:spacing w:after="{after}"/>')
        if indent:
            ppr.append(f'<w:ind w:left="{indent}"/>')
        if align:
            ppr.append(f'<w:jc w:val="{align}"/>')
        p = f'<w:pPr>{"".join(ppr)}</w:pPr>' if ppr else ''
        self.body.append(f'<w:p>{p}{_dx_runs(content)}</w:p>')

    def heading(self, level, text, anchor=None, page_break=False):
        content = self.bookmark(anchor, text) if anchor else text
        self.para(content, style=f'Heading{level}', page_break=page_break, keep_next=True)

    def lead(self, text):
        """A sentence that introduces the equation below it (kept on the same page)."""
        self.para(text, keep_next=True)

    def math(self, omml, note=None):
        """One or more equations (a list is written side by side) and an optional note."""
        parts = omml if isinstance(omml, (list, tuple)) else [omml]
        gap = '<w:r><w:t xml:space="preserve">          </w:t></w:r>'
        eqs = gap.join(f'<m:oMath>{o}</m:oMath>' for o in parts)
        extra = _dx_runs(['        ', _dx_run(note, italic=True, color='595959')]) if note else ''
        self.body.append(f'<w:p><w:pPr><w:pStyle w:val="Formula"/></w:pPr>{eqs}{extra}</w:p>')

    def table(self, rows, widths, header=1, size=16, fills=None, align=None):
        """rows: list of lists of cell content; fills: {row index: hex}; align: per column 'left'/'right'/'center'."""
        grid = ''.join(f'<w:gridCol w:w="{w}"/>' for w in widths)
        border = 'w:val="single" w:sz="4" w:space="0" w:color="BFBFBF"'
        out = [f'<w:tbl><w:tblPr><w:tblW w:w="{sum(widths)}" w:type="dxa"/>'
               f'<w:tblBorders><w:top {border}/><w:left {border}/><w:bottom {border}/><w:right {border}/>'
               f'<w:insideH {border}/><w:insideV {border}/></w:tblBorders><w:tblLayout w:type="fixed"/>'
               '<w:tblCellMar><w:top w:w="15" w:type="dxa"/><w:left w:w="60" w:type="dxa"/>'
               '<w:bottom w:w="15" w:type="dxa"/><w:right w:w="60" w:type="dxa"/></w:tblCellMar></w:tblPr>'
               f'<w:tblGrid>{grid}</w:tblGrid>']
        for ri, row in enumerate(rows):
            head = ri < header
            trpr = '<w:trPr><w:cantSplit/>' + ('<w:tblHeader/>' if head else '') + '</w:trPr>'
            cells = []
            for ci, (cell, w) in enumerate(zip(row, widths)):
                fill = _DX_HEAD_FILL if head else (fills or {}).get(ri)
                shd = f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>' if fill else ''
                jc = (align[ci] if align and not head else 'left')
                if head:
                    runs = _dx_run(cell, bold=True, color='FFFFFF', size=size) if isinstance(cell, str) and not isinstance(cell, _DxRaw) else _dx_runs(cell)
                else:
                    runs = str(_dx_run(cell, size=size)) if isinstance(cell, str) and not isinstance(cell, _DxRaw) else _dx_runs(cell)
                cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>{shd}</w:tcPr>'
                             f'<w:p><w:pPr><w:spacing w:before="0" w:after="0"/><w:jc w:val="{jc}"/></w:pPr>{runs}</w:p></w:tc>')
            out.append(f'<w:tr>{trpr}{"".join(cells)}</w:tr>')
        out.append('</w:tbl>')
        self.body.append(''.join(out))
        self.para('', after=60)

    def save(self, path, title, footer_text):
        import zipfile
        sect = (f'<w:sectPr><w:footerReference w:type="default" r:id="rIdFooter"/>'
                f'<w:pgSz w:w="{_DX_PAGE_W}" w:h="{_DX_PAGE_H}" w:orient="landscape"/>'
                f'<w:pgMar w:top="{_DX_MARGIN}" w:right="{_DX_MARGIN}" w:bottom="{_DX_MARGIN}" w:left="{_DX_MARGIN}" '
                'w:header="360" w:footer="360" w:gutter="0"/></w:sectPr>')
        document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                    f'<w:document xmlns:w="{_DX_W}" xmlns:m="{_DX_M}" xmlns:r="{_DX_R}"><w:body>'
                    + ''.join(self.body) + sect + '</w:body></w:document>')
        footer = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:ftr xmlns:w="{_DX_W}" xmlns:r="{_DX_R}">'
                  f'<w:p><w:pPr><w:pStyle w:val="Footer"/></w:pPr>{_dx_runs(footer_text)}'
                  '<w:r><w:t xml:space="preserve">   |   page </w:t></w:r>'
                  '<w:fldSimple w:instr=" PAGE "><w:r><w:t>1</w:t></w:r></w:fldSimple>'
                  '<w:r><w:t xml:space="preserve"> of </w:t></w:r>'
                  '<w:fldSimple w:instr=" NUMPAGES "><w:r><w:t>1</w:t></w:r></w:fldSimple></w:p></w:ftr>')
        now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        files = {
            '[Content_Types].xml': (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                '<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>'
                '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>'
                '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
                '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
                '</Types>'),
            '_rels/.rels': (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
                '</Relationships>'),
            'word/_rels/document.xml.rels': (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                '<Relationship Id="rIdSettings" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>'
                '<Relationship Id="rIdFooter" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>'
                '</Relationships>'),
            'word/document.xml': document,
            'word/styles.xml': _DX_STYLES,
            'word/settings.xml': (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:settings xmlns:w="{_DX_W}" xmlns:m="{_DX_M}">'
                                  '<w:defaultTabStop w:val="720"/><w:characterSpacingControl w:val="doNotCompress"/>'
                                  '<w:compat><w:compatSetting w:name="compatibilityMode" w:uri="http://schemas.microsoft.com/office/word" w:val="15"/></w:compat>'
                                  '<m:mathPr><m:mathFont m:val="Cambria Math"/><m:dispDef/></m:mathPr>'
                                  '</w:settings>'),
            'word/footer1.xml': footer,
            'docProps/core.xml': (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
                'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
                'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                f'<dc:title>{_dx_esc(title)}</dc:title><dc:creator>{_dx_esc(core.APP_NAME)}</dc:creator>'
                f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>'
                f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified></cp:coreProperties>'),
            'docProps/app.xml': (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
                f'<Application>{_dx_esc(core.APP_NAME)}</Application></Properties>'),
        }
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
            for name, data in files.items():
                z.writestr(name, data.encode('utf-8'))


_DX_STYLES = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{_DX_W}">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri" w:eastAsia="Calibri"/>
<w:sz w:val="19"/><w:szCs w:val="19"/><w:lang w:val="en-GB"/></w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="80" w:line="252" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>
<w:pPr><w:spacing w:before="0" w:after="60"/></w:pPr><w:rPr><w:b/><w:color w:val="20334B"/><w:sz w:val="44"/><w:szCs w:val="44"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Subtitle"><w:name w:val="Subtitle"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>
<w:pPr><w:spacing w:after="200"/></w:pPr><w:rPr><w:color w:val="595959"/><w:sz w:val="26"/><w:szCs w:val="26"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>
<w:pPr><w:keepNext/><w:pBdr><w:bottom w:val="single" w:sz="8" w:space="2" w:color="20334B"/></w:pBdr><w:spacing w:before="240" w:after="120"/><w:outlineLvl w:val="0"/></w:pPr>
<w:rPr><w:b/><w:color w:val="20334B"/><w:sz w:val="32"/><w:szCs w:val="32"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>
<w:pPr><w:keepNext/><w:spacing w:before="200" w:after="80"/><w:outlineLvl w:val="1"/></w:pPr>
<w:rPr><w:b/><w:color w:val="20334B"/><w:sz w:val="28"/><w:szCs w:val="28"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>
<w:pPr><w:keepNext/><w:spacing w:before="160" w:after="60"/><w:outlineLvl w:val="2"/></w:pPr>
<w:rPr><w:b/><w:color w:val="2F5496"/><w:sz w:val="22"/><w:szCs w:val="22"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Formula"><w:name w:val="Formula"/><w:basedOn w:val="Normal"/><w:qFormat/>
<w:pPr><w:spacing w:before="40" w:after="80"/><w:ind w:left="567"/></w:pPr><w:rPr><w:sz w:val="22"/><w:szCs w:val="22"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Step"><w:name w:val="Calculation step"/><w:basedOn w:val="Normal"/><w:qFormat/>
<w:pPr><w:spacing w:after="20"/><w:ind w:left="567"/></w:pPr><w:rPr><w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math" w:cs="Cambria Math"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Footer"><w:name w:val="footer"/><w:basedOn w:val="Normal"/>
<w:pPr><w:jc w:val="center"/></w:pPr><w:rPr><w:color w:val="7F7F7F"/><w:sz w:val="16"/><w:szCs w:val="16"/></w:rPr></w:style>
<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/><w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr></w:style>
</w:styles>'''


# --- small OMML (Word equation) builders --------------------------------------------------------

def _mr(text, plain=False):
    sty = '<m:rPr><m:sty m:val="p"/></m:rPr>' if plain else ''
    return f'<m:r>{sty}<m:t xml:space="preserve">{_dx_esc(text)}</m:t></m:r>'


def _mt(text):
    """Upright text inside an equation (numbers, operators); words are written as normal text."""
    if re.search(r'[A-Za-z]{2,}', text):
        return f'<m:r><m:rPr><m:nor/></m:rPr><m:t xml:space="preserve">{_dx_esc(text)}</m:t></m:r>'
    return _mr(text, plain=True)


def _mf(num, den):
    return f'<m:f><m:num>{num}</m:num><m:den>{den}</m:den></m:f>'


def _msub(base, sub):
    return f'<m:sSub><m:e>{base}</m:e><m:sub>{sub}</m:sub></m:sSub>'


def _md(inner, beg='(', end=')'):
    pr = '' if (beg, end) == ('(', ')') else f'<m:dPr><m:begChr m:val="{beg}"/><m:endChr m:val="{end}"/></m:dPr>'
    return f'<m:d>{pr}<m:e>{inner}</m:e></m:d>'


def _mv(name, sub=None):
    return _msub(_mr(name), _mt(sub) if sub and not sub[0].isalpha() else _mr(sub)) if sub else _mr(name)


def _drift_formulas(doc, x_bar):
    """Steps 2 to 4 for elements without a standard, corrected with the drift solution."""
    doc.heading(2, 'Steps 2 to 4: Drift solution')
    doc.lead('The drift solution is measured several times in the session. Its value at the time of each measurement, R(i), is '
             'calculated between the drift solutions before and after it. The correction factor f compares it with the first drift '
             'solution, R(1).')
    doc.math([_mr('f') + _md(_mr('i')) + _mt(' = ') + _mf(_mr('R') + _md(_mt('1')), _mr('R') + _md(_mr('i'))),
              _mr('C') + _mt(' = ') + x_bar + _mt(' × ') + _mr('f') + _md(_mr('i')) + _mt(' − ') + _mr('B') + _md(_mr('i'))])
    doc.para('Each sample blank is multiplied by its own factor before B is calculated between the blanks. The SD is multiplied by '
             'f. A drift solution with an RSD above ' + f'{core.CORRECTED_RSD_LIMIT:g} % is not used.')


def _correction_formulas(doc, project, model, x_bar, analysis):
    """Steps 2 to 4: the blank subtraction and the correction with the standards."""
    st = project.settings
    drift = sorted({r.element for r in analysis.results if any(n.startswith(core.DRIFT_NOTE_START) for n in r.notes)})
    elements = {r.element for r in analysis.results if 'BLOCKED' not in r.flags}
    if drift:
        _drift_formulas(doc, x_bar)
        if not elements - set(drift):
            return
        doc.para(f'This was used for {wording.names(drift)}. The other elements were corrected as follows.')
    one = sorted({r.element for r in analysis.results if r.cal_slope is not None and r.cal_intercept == 0
                  and len(core._planned_levels(project, r.element)) == 1})
    doc.heading(2, 'Step 2: Sample blank')
    blanks = [a for a in project.assignments.values() if a.role in ('Sample blank', 'Both blanks')]
    if len(blanks) == 1:
        doc.para('There is only one sample blank in this session. Its value B is subtracted from all samples: y = x̄ − B.')
    else:
        doc.lead('The sample blank is measured before (a) and after (b) the samples. Plasmatti calculates its value at the time of '
                 'each sample and subtracts it.')
        doc.math([_mr('B') + _md(_mr('i')) + _mt(' = ') + _mv('B', 'a') + _mt(' + ')
                 + _mf(_mr('i') + _mt(' − ') + _mr('a'), _mr('b') + _mt(' − ') + _mr('a')) + _mt(' × ')
                 + _md(_mv('B', 'b') + _mt(' − ') + _mv('B', 'a')),
                 _mr('y') + _mt(' = ') + x_bar + _mt(' − ') + _mr('B') + _md(_mr('i'))])

    if len(blanks) > 1:
        doc.para('If the blanks before and after a sample differ by more than the limit and by more than 10 % of the result, the result is '
                 'marked with \u2021. This does not change the calculation.')

    doc.heading(2, 'Step 3: Standards')
    doc.lead('The standard blank is subtracted from each standard. The standards are also measured before (p) and after (q) the '
             'samples, so their value at the time of each sample is calculated in the same way. L is the known concentration of the '
             'standard.')
    doc.math([_mr('S') + _mt(' = ') + _mt('standard') + _mt(' − ') + _mt('standard blank'), _mv('S', 'L') + _md(_mr('i')) + _mt(' = ')
             + _mv('S', 'L,p') + _mt(' + ') + _mf(_mr('i') + _mt(' − ') + _mr('p'), _mr('q') + _mt(' − ') + _mr('p'))
             + _mt(' × ') + _md(_mv('S', 'L,q') + _mt(' − ') + _mv('S', 'L,p'))])
    doc.para(f'A standard that is more than {int(core.STANDARD_CHECK_TOLERANCE * 100)} % wrong is marked. This does not change the calculation.')

    doc.heading(2, 'Step 4: Correction')
    L1, L2 = _mv('L', '1'), _mv('L', '2')
    S1, S2 = _mv('S', 'L1') + _md(_mr('i')), _mv('S', 'L2') + _md(_mr('i'))
    if model == 'two_point':
        doc.lead('The blank, the low standard (L₁) and the high standard (L₂) are connected with straight lines. The concentration C '
                 'of the sample is read from these lines.')
        doc.math(_mr('C') + _mt(' = ') + _mf(_mr('y') + _mt(' × ') + L1, S1), 'when y is not higher than the low standard')
        doc.math([_mr('C') + _mt(' = ') + L1 + _mt(' + ') + _mf(_mr('y') + _mt(' − ') + S1, _mr('a')),
                  _mr('a') + _mt(' = ') + _mf(S2 + _mt(' − ') + S1, L2 + _mt(' − ') + L1)],
                 'when y is higher than the low standard (a is the slope)')
        if one:
            doc.para(f'The session has only one standard concentration for {wording.names(one)}. There, the first formula is used for '
                     'all values of y.')
        doc.para('The SD is divided by the slope of the line. If the replicates lie on both sides of the low standard, each one is '
                 'converted separately, and the mean and the SD are calculated from these values.')
    else:
        doc.lead('Each sample is corrected with one standard L. The factor f of the standard and the concentration C are')
        doc.math([_mr('f') + _mt(' = ') + _mf(_mv('S', 'L') + _md(_mr('i')), _mr('L')),
                  _mr('C') + _mt(' = ') + _mf(_mr('y'), _mr('f')), _mv('s', 'C') + _mt(' = ') + _mf(_mr('s'), _mr('f'))])
        if model == 'single_standard':
            doc.para('The low standard is used for a sample with a mean of up to '
                     f'{explanations._n(st.high_standard_boundary_fraction)} × the high standard, and the high standard for all others.')
        else:
            doc.para(f'C is calculated with both standards. The limit T is {explanations._n(st.high_standard_boundary_fraction)} × the high '
                     'standard. The low standard is used when only its result is not higher than T, and the high standard when only its '
                     'result is higher than T. Otherwise, the user chooses.')
    doc.para('A result above the highest standard is marked, because it may be less accurate.')


def _calc_formulas(doc, project, analysis, solid, dry, unit):
    """Section 1: the general equations of this run, written once."""
    st = project.settings
    model, rule = st.correction_model, st.replicate_rule
    x_bar = '<m:bar><m:barPr><m:pos m:val="top"/></m:barPr><m:e>' + _mr('x') + '</m:e></m:bar>'
    doc.heading(1, '1  How the results are calculated', 'formulas', page_break=True)
    doc.para('All results in section 2 were calculated in these six steps. In the formulas, i is the number of the measurement. The '
             'concentrations are in mg/L until step 5.')

    doc.heading(2, 'Step 1: Replicates')
    doc.lead('The instrument measures each solution n times. The mean, the standard deviation (SD) and the relative standard '
             'deviation (RSD) are')
    doc.math([x_bar + _mt(' = ') + _mf(_mt('1'), _mr('n')) + _mt(' Σ ') + _mv('x', 'k')
             , _mr('s') + _mt(' = ') + f'<m:rad><m:radPr><m:degHide m:val="1"/></m:radPr><m:deg/><m:e>'
             + _mf(_mt('Σ ') + f'<m:sSup><m:e>{_md(_mv("x", "k") + _mt(" − ") + x_bar)}</m:e><m:sup>{_mt("2")}</m:sup></m:sSup>',
                   _mr('n') + _mt(' − 1')) + '</m:e></m:rad>'
             , _mt('RSD') + _mt(' = 100 × ') + _mf(_mr('s'), x_bar) + _mt(' %')])
    limits = [r.dl is not None for r in analysis.results]
    tested = ('Results below the limit are not tested.' if limits and all(limits) else 'All results are tested.' if not any(limits) else
              'Results below the limit are not tested. Results without a limit are tested.')
    if not st.auto_filter:
        doc.para('All replicates are kept, because no test for outlying replicates was chosen.')
    elif rule == 'dixon':
        doc.lead("Plasmatti then looks for an outlying replicate with Dixon's Q test at 95 %. It tests only the smallest or the largest "
                 'replicate, and only once.')
        doc.math(_mr('Q') + _mt(' = ') + _mf(_md(_mv('x', 'suspect') + _mt(' − ') + _mv('x', 'nearest'), '|', '|'),
                                           _mv('x', 'largest') + _mt(' − ') + _mv('x', 'smallest')),
                 'the replicate is removed if Q is larger than the value in the table')
        doc.table([['Replicates n'] + [str(k) for k in core.DIXON_Q95],
                   ['Q at 95 %'] + [f'{v:.3f}' for v in core.DIXON_Q95.values()]],
                  [1700] + [700] * len(core.DIXON_Q95), size=17)
        doc.para(f'{tested} The test is used with 4 to 10 replicates. The values in the table are from Rorabacher, Anal. Chem. 63 '
                 '(1991) 139–146.')
    elif rule == 'grubbs':
        doc.lead("Plasmatti then looks for an outlying replicate with Grubbs' test at 95 %. It tests only the replicate that is farthest "
                 'from the mean, and only once.')
        doc.math(_mr('G') + _mt(' = ') + _mf(_md(_mv('x', 'suspect') + _mt(' − ') + x_bar, '|', '|'), _mr('s')),
                 'the replicate is removed if G is larger than the value in the table')
        ns = list(range(4, 11))
        doc.table([['Replicates n'] + [str(k) for k in ns],
                   ['G at 95 %'] + [f'{core.grubbs_critical(k):.3f}' for k in ns]],
                  [1700] + [700] * len(ns), size=17)
        doc.para(f'{tested} The test is used with 4 to 30 replicates. The values in the table are (n − 1)/√n × √(t² / (n − 2 + t²)). Here, t is the upper 0.05/(2n) point of '
                 "Student's t with n − 2 degrees of freedom (Grubbs, Technometrics 11 (1969) 1–21).")
    if any(getattr(a, 'replicate_exclusions', None) for a in project.assignments.values()):
        doc.para('Replicates that were removed by hand are listed with the reason. For these results, the test is not used.')
    doc.para('If no replicate was removed, Plasmatti uses the mean and the SD from the instrument, because they have more digits.')

    if model == 'instrument':
        doc.heading(2, 'Step 2: Sample blank')
        doc.para('The results of the instrument are not corrected in this session. The sample blank is not subtracted.')
        doc.heading(2, 'Step 3: Standards')
        doc.para(f'The standards and the sample blanks are only checked. A standard that is more than {int(core.STANDARD_CHECK_TOLERANCE * 100)} % '
                 'wrong is marked with \u2020. A sample blank that is higher than the limit and higher than 10 % of the result is marked '
                 'with \u2021. The result can then be less accurate.')
        doc.heading(2, 'Step 4: Correction')
        doc.para('There is no correction. The concentration C of the measured solution is the mean from step 1.')
    else:
        _correction_formulas(doc, project, model, x_bar, analysis)

    doc.heading(2, 'Step 5: Result')
    if solid:
        doc.lead('The concentration is converted to mg/kg with the final volume V (mL), the mass m (g) and the dilution factor D.')
        doc.math([_mt('Result') + _mt(' = ') + _mr('C') + _mt(' × ') + _mf(_mr('V'), _mr('m')) + _mt(' × ') + _mr('D')
                  , _mt('SD') + _mt(' = ') + _mv('s', 'C') + _mt(' × ') + _mf(_mr('V'), _mr('m')) + _mt(' × ') + _mr('D')])
        if dry:
            doc.math(_mv('m', 'dry') + _mt(' = ') + _mr('m') + _mt(' × ') + _md(_mt('1 − ') + _mf(_mt('moisture'), _mt('100'))),
                     'the results refer to the dry mass')
    else:
        doc.lead('The concentration is multiplied by the dilution factor D.')
        doc.math([_mt('Result') + _mt(' = ') + _mr('C') + _mt(' × ') + _mr('D'),
                  _mt('SD') + _mt(' = ') + _mv('s', 'C') + _mt(' × ') + _mr('D')])
    if unit not in ('mg/kg', 'mg/L'):
        factor = core.unit_choices(st.sample_type)[unit]
        doc.para(f'The results are shown in {unit}. This is the value in {"mg/kg" if solid else "mg/L"} × {explanations._n(factor)}.')

    doc.heading(2, 'Step 6: Limit and rounding')
    if any(limits):
        kinds = {wording.limit_kind(r.limit_kind) for r in analysis.results if r.dl is not None}
        kind = kinds.pop() if len(kinds) == 1 else 'limit'
        if solid and st.limit_policy == 'lab_stored':
            text = f'The {kind} in mg/kg comes from the table.'
        elif solid:
            text = f'The {kind} is converted to mg/kg in the same way as the results.'
        elif st.dilution_limit_policy == 'scale_with_dilution':
            text = f'The {kind} is multiplied by the dilution factor.'
        else:
            text = f'The {kind} is not multiplied by the dilution factor.'
        doc.para(text + ' A result below it is shown as, for example, <0.013, without an SD.')
    else:
        doc.para('No limits were given, so no result is shown as below a limit.')
    base = 'mg/kg' if solid else 'mg/L'
    doc.para('Numbers below 10 are shown with three decimals, below 100 with two, below 1000 with one, and larger numbers without '
             'decimals. A number below 0.0005 is shown with two significant digits. The SD has one more decimal.' + (f' This is decided with the value in {base}.' if unit != base else ''))

    doc.heading(2, 'Choice of the wavelength')
    bases = set(analysis.channel_basis.values())
    doc.para('Plasmatti calculates the average error of the standards at each wavelength. The wavelength with the smallest error is used.')
    if 'calibration' in bases:
        doc.lead('The calibration standards of the instrument were used. L is the known concentration of a standard, and N is the number '
                 'of standards.')
        doc.math(_mt('error') + _mt(' = ') + _mf(_mt('1'), _mr('N')) + _mt(' Σ ')
                 + _mf(_md(_mt('calculated') + _mt(' − ') + _mr('L'), '|', '|'), _mr('L')) + _mt(' × 100 %'))
        doc.para('Only wavelengths with all calibration standards, with a value for at least half of the samples and, if possible, with a '
                 'limit are compared.')
    if 'check' in bases or 'none' in bases:
        others = sorted(el for el, b in analysis.channel_basis.items() if b == 'check')
        lead = ('The standards measured with the samples were used' + (f' for {wording.names(others)}' if 'calibration' in bases and others else '')
                + '. S is the value from step 3, L is the known concentration, and N is the number of values.')
        doc.lead(lead)
        if st.channel_score != 'mg_l':
            doc.math(_mt('error') + _mt(' = ') + _mf(_mt('1'), _mr('N')) + _mt(' Σ ')
                     + _mf(_md(_mr('S') + _mt(' − ') + _mr('L'), '|', '|'), _mr('L')) + _mt(' × 100 %'))
        else:
            doc.math(_mt('error') + _mt(' = ') + _mf(_mt('1'), _mr('N')) + _mt(' Σ ')
                     + _md(_mr('S') + _mt(' − ') + _mr('L'), '|', '|') + _mt('  mg/L'))
        if any(c.preference_order is not None for c in project.channels.values()):
            doc.para('Your preferred wavelength (priority 1) is kept, unless a wavelength with priority 2 is better by more than '
                     f'{explanations._n(100 * st.relative_preference_tolerance)} %.')


def _other_wavelength_text(r, short=False):
    """Which other wavelength was used for this result, and why."""
    note = next((n for n in r.notes if n.startswith('Calculated on ')), '')
    m = re.match(r'Calculated on (.+?) because (.+?) has no value for this sample\.', note)
    if not m:
        return f'Calculated at another wavelength ({r.channel}).'
    if short:
        return f'Calculated at another wavelength, because {m[2]} has no value for this sample.'
    text = f'Calculated at another wavelength ({m[1]}), because {m[2]} has no value for this sample.'
    n = re.search(r'(\d+) samples? above the limit on both, median ratio ([\d.]+)', note)
    if n:
        text += f' In {n[1]} other samples, the two wavelengths agree (median ratio {n[2]}).'
    return text


def _plus(x):
    """A difference with its sign and one decimal; 0.0 without a sign."""
    text = f'{x:+.1f}'
    return '0.0' if text in ('+0.0', '-0.0') else text


def _calc_notes(r, rec, short=False):
    """The remarks of one result, as sentences. short=True: for section 3, without the details of section 2."""
    if rec.get('stop') or 'BLOCKED' in r.flags:
        return [f'Not calculated. {(rec.get("stop") or wording.reason_text(r)).rstrip(".")}.']
    out = []
    if rec.get('removed'):
        who = [str(k) for k in rec['removed']]
        by_hand = next((n for n in r.notes if n.startswith('Excluded by the analyst')), '')
        reason = re.search(r'\((.+)\); ', by_hand)
        how = ('by hand' + (f', {reason[1]}' if reason else '')) if by_hand else core.replicate_test_name(r.replicate_rule)
        out.append(f'{"Replicate" if len(who) == 1 else "Replicates"} {wording.names(who)} {"was" if len(who) == 1 else "were"} removed ({how}).')
    kept = next((n for n in r.notes if n.startswith('All replicates used by the analyst')), '')
    if kept:
        out.append(f'All replicates were used (by hand, {re.search(r"[(](.+)[)]; ", kept)[1]}).')
    for text in wording.special_texts(r, all_marks=not short):
        out.append(_other_wavelength_text(r, short) if text.startswith('Calculated at another') else text + '.')
    if not short:
        if any(f.startswith('BELOW_') for f in r.flags):
            out.append('Below the limit.')
        out += [n for n in r.notes if n.startswith(('The dilutions differ', 'Another wavelength was not used',
                                                    f'No other wavelength of {r.element} has usable standards'))]
        if r.dilution_note and core.NOT_CHECKED_START in r.dilution_note:
            out.append('This dilution could not be compared with another one.')
    return out


EXAMPLE_NAMES = (
    (r'^Replicates \(mg/L\): (.*)$', 'Replicates', r'\1 mg/L'),
    (r'^RSD = (.*) \(instrument value\)$', 'RSD', r'\1 (from the instrument)'),
    (r'^RSD = (.*)$', 'RSD', r'\1'),
    (r'^(?:Grubbs|Dixon): (.*)$', 'Outlier test', r'\1'),
    (r'^([GQ]) = ([\d.]+) ≤ \1_crit ([\d.]+).*$', '', r'\1 = \2, which is not larger than \3, so all replicates are used'),
    (r'^([GQ]) = ([\d.]+) > \1_crit ([\d.]+): replicate (\d+) \((.*)\) is an outlier and is removed\.$', '',
     r'\1 = \2, which is larger than \3, so replicate \4 (\5) is removed'),
    (r'^([GQ]) = ([\d.]+) > \1_crit ([\d.]+), but .*below the limit.*$', '',
     r'\1 = \2, which is larger than \3, but the result is below the limit, so all replicates are used'),
    (r'^x̄ = (.*) mg/L, s = (.*) mg/L \(the instrument.*$', 'Mean and SD (x̄, s)', r'\1 and \2 mg/L (from the instrument)'),
    (r'^x̄ = (.*) mg/L;  s = (.*) mg/L;.*$', 'Mean and SD (x̄, s)', r'\1 mg/L and \2 mg/L'),
    (r'^x̄ = (.*)$', 'Mean and SD (x̄, s)', r'\1'),
    (r'^B\(\d+\) = (.*)$', 'Sample blank (B)', r'\1'),
    (r'^y = x̄ - B = (.*)$', 'Mean minus blank (y)', r'\1'),
    (r'^y > S_\S+: line through both standards, slope a = (.*)$', 'Slope (a)', r'\1'),
    (r'^y ≤ S_\S+: line through zero and the low standard:  C = (.*)$', 'Measured solution (C)', r'\1'),
    (r'^C = (.*?)(?:   \(intercept.*\))?$', 'Measured solution (C)', r'\1'),
    (r'^Result = (.*)$', 'Result', r'\1'),
    (r'^SD     = (.*)$', 'SD', r'\1'),
)


def example_rows(lines, r):
    """The lines of one calculation as [(name, calculation)]: a short name first, with the letter of the formula."""
    rows, standards = [], 0
    total = sum(bool(re.match(r'^\s*S_\S+\(\d+\) = ', x)) for x in lines)
    for line in lines:
        text = line.strip()
        if not text:
            continue
        m = re.match(r'^S_(\S+)\(\d+\) = (.*)$', text)
        if m:
            standards += 1
            rows.append((('Standard' if total == 1 else 'Low standard' if standards == 1 else 'High standard') + f' (S, {m[1]} mg/L)', m[2] + (' mg/L' if ' = ' in m[2] else '')))
            continue
        if text.startswith(('Limit ', 'No limit for')):
            shown = f'{r.reported}' + ('' if r.sd_display in ('', core.NO_SD) else f' ± {r.sd_display}') + f' {r.units}'
            rows.append(('Shown in the results', shown + (f' ({wording.limit_kind(r.limit_kind)} {core.format_dl(float(f"{r.dl:.4g}"))} {r.units})' if r.dl is not None else ' (no limit)')))
            continue
        if text.startswith('Note: ') or text.startswith('Digest solution'):
            continue
        for pattern, name, new in EXAMPLE_NAMES:
            if re.match(pattern, text):
                rows.append((name, re.sub(pattern, new, text)))
                break
        else:
            rows.append(('', text))
    return rows


def _calc_example(results):
    """The result written out in full for an element: a normal measured one if possible."""
    def has(rec, *keys):
        return all(k in rec for k in keys)
    for pick in (lambda r, rec: r.category == 'ok' and has(rec, 'value') and rec.get('removed'),
                 lambda r, rec: r.category == 'ok' and has(rec, 'value'),
                 lambda r, rec: has(rec, 'value'),
                 lambda r, rec: True):
        for item in results:
            if pick(item[0], item[2]):
                return item
    return None


def _check_table(doc, el, pct):
    """The wavelengths of an element with the errors of the standards measured with the samples."""
    nterms = max([len(c['terms']) for c in el['channels']] + [0])
    heads = []
    for c in el['channels']:
        if len(c['terms']) == nterms and nterms:
            heads = [f'{explanations._n(t[0])} mg/L {("before" if k % 2 == 0 else "after")}' for k, t in enumerate(c['terms'])]
            break
    rows = [['Wavelength', 'Priority'] + (heads or ['Standards']) + ['Average error' + (' (%)' if pct else ' (mg/L)'), 'Used']]
    fills = {}
    for c in el['channels']:
        cells = [c['channel'], str(c['preference'] or '-')]
        terms = [f'{_plus(t[2])} %' if pct else f'{t[3]:.4g}' for t in c['terms']]
        cells += (terms + [''] * (len(heads) - len(terms))) if heads else ['incomplete']
        cells += [explanations._n(c['score'], 4) if c['score'] is not None else 'no value', '\u2713' if c['chosen'] else '']
        if c['chosen']:
            fills[len(rows)] = _DX_CHOSEN
        rows.append(cells)
    ncol = len(rows[0])
    w0 = [2600, 1100]
    rest = (_DX_TEXT_W - sum(w0) - 1400 - 800)
    mid = max(1, ncol - 4)
    widths = w0 + [min(1500, rest // mid)] * mid + [1400, 800]
    doc.table(rows, widths, size=16, fills=fills, align=['left', 'center'] + ['right'] * (ncol - 3) + ['center'])


def _readback_table(doc, el):
    """The wavelengths of an element with the calibration standards read back on the instrument's line, best first."""
    levels = sorted({lvl for c in el['channels'] for lvl, _ in c['readback']})
    rows = [['Wavelength'] + [f'Standard {explanations._n(x)} mg/L' for x in levels] + ['Average error (%)', 'Used']]
    fills = {}
    for c in sorted(el['channels'], key=lambda c: (c['score'] is None, c['score'] or 0, c['channel'])):
        back = dict((lvl, value) for lvl, value in c['readback'])
        if c['chosen']:
            fills[len(rows)] = _DX_CHOSEN
        rows.append([c['channel']] + [explanations._n(back[x], 5) if x in back else '-' for x in levels]
                    + [explanations._n(c['score'], 3) if c['score'] is not None else 'no value',
                       '\u2713' if c['chosen'] else ''])
    mid = max(1, len(levels))
    width = min(1900, (_DX_TEXT_W - 2600 - 1900 - 800) // mid)
    doc.table(rows, [2600] + [width] * len(levels) + [1900, 800], size=16, fills=fills,
              align=['left'] + ['right'] * (len(levels) + 1) + ['center'])


def write_calculation_docx(project, analysis, path):
    """'Calculations explained.docx': rules once, then per element the wavelength choice, the standards, one worked
    example and a table of every sample; flagged results at the end. Returns the CHECK lines (there should be none)."""
    st = project.settings
    solid = st.sample_type == 'Solid'
    dry = solid and st.reporting_basis == 'dry'
    unit = core.report_unit(st)
    _, checks, model = explanations.calculation_model(project, analysis)
    doc = _DxDoc()
    run_name = core.run_name(st)

    # --- cover ------------------------------------------------------------------------------
    doc.para('Detailed explanations', style='Title')
    doc.para(f'{run_name}  -  {core.APP_NAME}', style='Subtitle')
    removed = sum(len(rec.get('removed') or []) for el in model['elements'] for _, _, rec in el['results'])
    above = sum(1 for el in model['elements'] for _, _, rec in el['results'] if rec.get('above'))
    counts = defaultdict(int)
    for r in analysis.results:
        counts[core.screen_category(r)] += 1
    std_checks = len(getattr(analysis, 'standard_checks', None) or [])
    method_shown = core.method_name(st) or 'not named in the file names'
    has_limits = wording.has_limits(analysis)
    for text in wording.first_lines(project):
        doc.para(_dx_run(text, bold=True))
    doc.heading(2, 'About this session')
    doc.table([list(r) for r in wording.session_rows(project, analysis)], [2600, 8800], header=0, size=18)
    doc.heading(2, 'Calculation rules')
    rules = [list(r) for r in wording.rule_rows(project, analysis)]
    rules.append(['Mean and SD', 'From the instrument. Plasmatti calculates them only when a replicate was removed.'
                  if st.statistics_basis == 'instrument_when_unfiltered' else 'Calculated from the replicates'])
    rules.append(['Changes by hand', ' '.join(wording.changes_by_hand(project, analysis))])
    doc.table(rules, [2600, 8800], header=0, size=18)
    doc.heading(2, 'Summary')
    overview = [['', 'Number'], ['Results', str(len(analysis.results))]]
    overview += [[wording.group_label(k, has_limits), str(counts.get(k, 0))] for k in ('ok', 'below_limit', 'attention', 'blocked')
                 if has_limits or k != 'below_limit']
    overview += [['Replicates removed', str(removed)], ['Above the highest standard', str(above)],
                 [f'Standards more than {int(core.STANDARD_CHECK_TOLERANCE * 100)} % wrong', str(std_checks)]]
    doc.table(overview, [5000, 1600], size=18, align=['left', 'right'])
    doc.para('Plasmatti calculated all results a second time with a separate part of the program and compared them. Differences '
             f'found: {len(checks)}. The choice of the blanks and standards for each sample is not part of this check.')
    if checks:
        for line in checks[:50]:
            doc.para(_dx_run(line, color='C00000'), indent=567)

    # --- contents -----------------------------------------------------------------------------
    doc.heading(2, 'Contents')
    doc.para([_dx_link('formulas', '1  How the results are calculated')])
    doc.para([_dx_link('elements', '2  Results by element')])
    links = [_dx_link(f'el{i}', el['element']) for i, el in enumerate(model['elements'])]
    per = max(1, min(16, len(model["elements"])))
    if links:
        rows = [links[k:k + per] + [''] * (per - len(links[k:k + per])) for k in range(0, len(links), per)]
        doc.table(rows, [_DX_TEXT_W // per] * per, header=0, size=18, align=['center'] * per)
    doc.para([_dx_link('flagged', '3  Results to check')])
    doc.para(_dx_run('How to cite Plasmatti: ' + core.APP_CITATION_TEXT, italic=True, color='595959'))

    _calc_formulas(doc, project, analysis, solid, dry, unit)

    # --- per element ---------------------------------------------------------------------------
    flagged = []
    doc.heading(1, '2  Results by element', 'elements', page_break=True)
    doc.para('For each element, this section shows the choice of the wavelength, the standards and blanks, one complete calculation, '
             'and all samples in a table. Replicates with a line through them were removed. Orange rows need attention, and gray rows '
             'were not calculated.')
    res_unit = unit
    first_el = True
    for i, el in enumerate(model['elements']):
        element, chosen = el['element'], el['chosen']
        doc.heading(2, chosen or f'{element} (no wavelength)', f'el{i}', page_break=not first_el)
        first_el = False
        # wavelength choice
        doc.heading(3, 'Choice of the wavelength')
        pct = st.channel_score != 'mg_l'
        on_calibration = el.get('basis') == 'calibration'
        if on_calibration:
            _readback_table(doc, el)
        if not on_calibration:
            _check_table(doc, el, pct)
        doc.para(el['sentence'])
        for text in el['spectral']:
            doc.para([_dx_run(text.split(': ', 1)[0] + ': ', bold=True), text.split(': ', 1)[1]])
        for text in el['calibration']:
            doc.para(text)
        if not chosen:
            continue
        # standards and blanks
        doc.heading(3, 'Standards and blanks' + (' (only checked)' if st.correction_model == 'instrument' else ''))
        rows = [['Standard (mg/L)', 'When', 'Measurement', 'Name', 'Measured (mg/L)', 'Standard blank (mg/L)',
                 'Measured minus blank, S (mg/L)', 'Difference']]
        fills = {}
        for s in el['standards']:
            off = abs(s['pct']) > core.STANDARD_CHECK_TOLERANCE * 100
            if off:
                fills[len(rows)] = _DX_ATTENTION
            rows.append([explanations._n(s['level']), s['when'], str(s['seq']), s['name'],
                         explanations._n(s['raw']) if s['raw'] is not None else '-',
                         (f'{explanations._n(s["blank"])} (measurement {s["blank_seq"]})' if s['blank'] is not None else '-'),
                         explanations._n(s['S']), _DxRaw(_dx_run(f'{_plus(s["pct"])} %', bold=off, size=16))])
        doc.table(rows, [1400, 850, 1250, 2500, 1500, 2600, 1900, 1200], size=16, fills=fills,
                  align=['right', 'left', 'center', 'left', 'right', 'right', 'right', 'right'])
        for text in el['standard_checks']:
            doc.para(_dx_run(text, color='9A3412'))
        if el['blanks']:
            doc.para([_dx_run('Sample blanks: ', bold=True),
                      '; '.join(f'measurement {s} = {explanations._n(v)} mg/L' if v is not None else f'measurement {s}: no value'
                                for s, v in el['blanks'])])
        cfg = project.channels[chosen]
        lim = cfg.dl_mg_kg if st.sample_type == core.SOLID_CALIBRATED or (solid and st.limit_policy == 'lab_stored') else cfg.dl_mg_l
        if lim is not None:
            lim_unit = 'mg/kg' if lim is cfg.dl_mg_kg and lim is not cfg.dl_mg_l else 'mg/L'
            doc.para([_dx_run(f'{wording.limit_kind(cfg.limit_kind)} of this wavelength: ', bold=True), f'{explanations._n(lim)} {lim_unit}'])
        # one complete calculation
        ex = _calc_example(el['results'])
        if ex is not None:
            r, lines, rec = ex
            doc.heading(3, f'Example: {element} in {r.report_name}')
            found = example_rows(lines[1:], r)
            doc.table([[a, _DxRaw(_dx_run(b, size=17, color='C00000' if b.startswith('CHECK') else None))] for a, b in found],
                      [3000, _DX_TEXT_W - 3000], header=0, size=17)
        # every sample
        doc.heading(3, 'All samples')
        res_head = ('Result' + f' ({res_unit})')
        factor_head = 'V/m × dilution' if solid else 'Dilution factor'
        rows = [['Sample', 'Measurement', 'Replicates (mg/L)', 'Outlier test', 'Mean (mg/L)', 'Sample blank', 'Mean minus blank', 'Line used',
                 'Measured solution', factor_head, res_head, 'SD', 'Shown in the results', 'Remark']]
        fills = {}
        for r, lines, rec in el['results']:
            vals = rec.get('values') or []
            rem = set(rec.get('removed') or [])
            reps = []
            for k, v in enumerate(vals):
                if k:
                    reps.append(_dx_run(', ', size=16))
                reps.append(_dx_run(f'{v:.4g}', size=16, strike=(k + 1) in rem, color='C00000' if (k + 1) in rem else None))
            notes = _calc_notes(r, rec)
            name = r.report_name
            sample_cell = name
            if r.category in ('attention', 'blocked') or rec.get('above') or rec.get('removed'):
                anchor = f'res{len(flagged)}'
                sample_cell = doc.bookmark(anchor, _dx_run(name, size=16))
                flagged.append((anchor, element, r, _calc_notes(r, rec, short=True)))
            if r.category == 'attention':
                fills[len(rows)] = _DX_ATTENTION
            elif r.category == 'blocked':
                fills[len(rows)] = _DX_BLOCKED
            if solid and 'm' in rec:
                fac = explanations._n(rec['V'] / rec['m'] * rec['D'], 4)
            else:
                fac = explanations._n(rec.get('D'), 4) if 'D' in rec else ''
            reported = r.reported + ('' if r.category in ('below_limit', 'blocked') or r.sd_display in ('', core.NO_SD)
                                     else f' ± {r.sd_display}')
            rows.append([sample_cell, str(r.sequence), _DxRaw(''.join(reps)) if reps else '-', rec.get('test', ''),
                         explanations._n(rec['xbar'], 4) if 'xbar' in rec else '', explanations._n(rec['B'], 4) if 'B' in rec else '',
                         explanations._n(rec['y'], 4) if 'y' in rec else '', rec.get('segment', ''),
                         explanations._n(rec['C'], 4) if 'C' in rec else '', fac,
                         explanations._n(rec['value'], 4) if 'value' in rec else '', explanations._n(rec['sd'], 2) if rec.get('sd') is not None else '',
                         _DxRaw(_dx_run(reported, bold=True, size=16)), ' '.join(notes)])
        doc.table(rows, [1450, 1000, 2100, 1150, 850, 850, 850, 700, 950, 850, 950, 750, 1150, 1698], size=16, fills=fills,
                  align=['left', 'center', 'left', 'left'] + ['right'] * 3 + ['center'] + ['right'] * 5 + ['left'])

    # --- flagged -------------------------------------------------------------------------------
    doc.heading(1, '3  Results to check', 'flagged', page_break=True)
    checks_shown = wording.checks_to_show(analysis)
    if flagged or checks_shown:
        doc.para('These results are special in some way. Click a sample to see its calculation.' if flagged else
                 'Some standards were not measured correctly.')
        for el, sentence in checks_shown:
            doc.para(sentence.replace('A standard was', f'A standard of {el} was', 1))
        if flagged:
            rows = [['Element', 'Sample', 'Wavelength', f'Result ({unit})', 'Remark']]
            for anchor, element, r, notes in flagged:
                rows.append([element, _dx_link(anchor, r.report_name), r.channel, r.reported + core.mark_symbols(r), ' '.join(notes)])
            doc.table(rows, [1100, 2600, 2400, 1700, _DX_TEXT_W - 7800], size=17)
    else:
        doc.para('There are no results to check.')
    doc.body = [core.own_unit(project, x) for x in doc.body]
    doc.save(path, f'Detailed explanations - {run_name}',
             [f'{core.APP_NAME}  |  Detailed explanations  |  {run_name}'])
    return checks
