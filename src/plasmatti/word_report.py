"""The detailed explanations as a Word document (written with the standard library)."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from datetime import timezone
from pathlib import Path
import re

from . import core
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


def _correction_formulas(doc, st, model, x_bar):
    """Steps 2 to 4: the blank subtraction and the correction with the standards."""
    doc.heading(2, 'Step 2 - Sample blank')
    doc.lead('The sample blank at measurement i is interpolated between the sample blanks measured before (a) and after (b) '
             'the samples, and subtracted:')
    doc.math([_mr('B') + _md(_mr('i')) + _mt(' = ') + _mv('B', 'a') + _mt(' + ')
             + _mf(_mr('i') + _mt(' − ') + _mr('a'), _mr('b') + _mt(' − ') + _mr('a')) + _mt(' × ')
             + _md(_mv('B', 'b') + _mt(' − ') + _mv('B', 'a')),
             _mr('y') + _mt(' = ') + x_bar + _mt(' − ') + _mr('B') + _md(_mr('i'))])

    doc.heading(2, 'Step 3 - Standards')
    doc.lead('Each standard reading has the standard blank measured before it subtracted. A standard of nominal level L is '
             'measured before (p) and after (q) the samples; its value at measurement i is interpolated in the same way:')
    doc.math([_mr('S') + _mt(' = ') + _mt('reading') + _mt(' − ') + _mt('standard blank'), _mv('S', 'L') + _md(_mr('i')) + _mt(' = ')
             + _mv('S', 'L,p') + _mt(' + ') + _mf(_mr('i') + _mt(' − ') + _mr('p'), _mr('q') + _mt(' − ') + _mr('p'))
             + _mt(' × ') + _md(_mv('S', 'L,q') + _mt(' − ') + _mv('S', 'L,p'))])
    doc.para(f'A standard more than {int(core.STANDARD_CHECK_TOLERANCE * 100)} % from its nominal value is marked in the standards '
             'table (information only; nothing is changed).')

    doc.heading(2, 'Step 4 - Concentration in the measured solution')
    L1, L2 = _mv('L', '1'), _mv('L', '2')
    S1, S2 = _mv('S', 'L1') + _md(_mr('i')), _mv('S', 'L2') + _md(_mr('i'))
    if model == 'two_point':
        doc.lead('Calibration line through the blank (zero), the low standard L₁ and the high standard L₂:')
        doc.math(_mr('C') + _mt(' = ') + _mf(_mr('y') + _mt(' × ') + L1, S1), 'if y ≤ S_L1(i): line through zero and the low standard')
        doc.math([_mr('C') + _mt(' = ') + L1 + _mt(' + ') + _mf(_mr('y') + _mt(' − ') + S1, _mr('a')),
                  _mr('a') + _mt(' = ') + _mf(S2 + _mt(' − ') + S1, L2 + _mt(' − ') + L1)],
                 'if y > S_L1(i): line through the low and the high standard (slope a)')
        doc.para('The SD is divided by the slope of the part of the line that was used: s_C = s / a '
                 '(below the low standard a = S_L1(i) / L₁). When the kept replicates lie on both sides of '
                 'S_L1(i), each replicate is converted with its own line, and the result and its SD are the mean '
                 'and the sample SD of these converted replicates.')
    else:
        doc.lead('One standard L is used. Its factor f and the concentration are')
        doc.math([_mr('f') + _mt(' = ') + _mf(_mv('S', 'L') + _md(_mr('i')), _mr('L')),
                  _mr('C') + _mt(' = ') + _mf(_mr('y'), _mr('f')), _mv('s', 'C') + _mt(' = ') + _mf(_mr('s'), _mr('f'))])
        if model == 'single_standard':
            doc.para(f'The low standard is used if the raw mean x̄ ≤ T = {explanations._n(st.high_standard_boundary_fraction)} × the high '
                     'level, otherwise the high standard (unless the analyst chose one).')
        else:
            doc.para(f'One standard, asking when unclear: C is calculated with both standards; T = {explanations._n(st.high_standard_boundary_fraction)} × '
                     'the high level. The low standard is used if only C_low ≤ T, the high one if only C_high > T; '
                     'otherwise the analyst decides.')
    doc.para('A concentration above the highest standard is extrapolated and noted ("dilute and measure again").')


def _calc_formulas(doc, st, solid, dry, unit):
    """Section 1: the general equations of this run, written once."""
    model, rule = st.correction_model, st.replicate_rule
    x_bar = '<m:bar><m:barPr><m:pos m:val="top"/></m:barPr><m:e>' + _mr('x') + '</m:e></m:bar>'
    doc.heading(1, '1  How each result is calculated', 'formulas', page_break=True)
    doc.para('Every result in section 2 follows these steps, in this order. i is the measurement number of the sample '
             '(its place in the instrument sequence). Concentrations are in mg/L of the measured solution until step 5.')

    doc.heading(2, 'Step 1 - Replicates: mean, SD and outlying replicates')
    doc.lead('The instrument exports n replicate readings x₁ to xₙ. Their mean, standard deviation and relative standard deviation are')
    doc.math([x_bar + _mt(' = ') + _mf(_mt('1'), _mr('n')) + _mt(' Σ ') + _mv('x', 'k')
             , _mr('s') + _mt(' = ') + f'<m:rad><m:radPr><m:degHide m:val="1"/></m:radPr><m:deg/><m:e>'
             + _mf(_mt('Σ ') + f'<m:sSup><m:e>{_md(_mv("x", "k") + _mt(" − ") + x_bar)}</m:e><m:sup>{_mt("2")}</m:sup></m:sSup>',
                   _mr('n') + _mt(' − 1')) + '</m:e></m:rad>'
             , _mt('RSD') + _mt(' = 100 × ') + _mf(_mr('s'), x_bar) + _mt(' %')])
    if not st.auto_filter:
        doc.para('Removal of outlying replicates is switched off for this run: all replicates are kept.')
    elif rule == 'dixon':
        doc.lead("Outlying replicates: Dixon's Q test at 95 % confidence. Only the most extreme replicate (the smallest or the "
                 'largest) is tested, once:')
        doc.math(_mr('Q') + _mt(' = ') + _mf(_md(_mv('x', 'suspect') + _mt(' − ') + _mv('x', 'nearest'), '|', '|'),
                                           _mv('x', 'largest') + _mt(' − ') + _mv('x', 'smallest')),
                 'the replicate is removed if Q > Q_crit')
        doc.table([['Replicates n'] + [str(k) for k in core.DIXON_Q95],
                   ['Q_crit (95 %)'] + [f'{v:.3f}' for v in core.DIXON_Q95.values()]],
                  [1700] + [700] * len(core.DIXON_Q95), size=17)
        doc.para('The test is used only when the result without removal is at or above the limit. Results below the limit '
                 'keep all replicates (removing one there would not change the reported "<limit").')
    elif rule == 'grubbs':
        doc.lead("Outlying replicates: Grubbs' test at 95 % confidence, two-sided. Only the replicate farthest from the mean "
                 '(the smallest or the largest) is tested, once:')
        doc.math(_mr('G') + _mt(' = ') + _mf(_md(_mv('x', 'suspect') + _mt(' − ') + x_bar, '|', '|'), _mr('s')),
                 'the replicate is removed if G > G_crit')
        ns = list(range(4, 11))
        doc.table([['Replicates n'] + [str(k) for k in ns],
                   ['G_crit (95 %)'] + [f'{core.grubbs_critical(k):.3f}' for k in ns]],
                  [1700] + [700] * len(ns), size=17)
        doc.para('G_crit = (n − 1)/√n × √(t² / (n − 2 + t²)), where t is the upper 0.05/(2n) point of Student\'s t with '
                 'n − 2 degrees of freedom (Grubbs, Technometrics 11 (1969) 1–21). The test is used only when the result '
                 'without removal is at or above the limit. Results below the limit keep all replicates.')
    if st.auto_filter and rule in core.REPLICATE_RULES:
        doc.para('The analyst can instead exclude replicates of a sample by hand, with a reason (at least three remain). '
                 f'For that result {core.replicate_test_name(rule)} is not used; the exclusion and its reason are shown '
                 'with the result and saved in the project.')
    doc.para("If no replicate was removed, the instrument's own mean and SD are used (they carry more digits than the "
             'exported replicates); otherwise x̄ and s are recalculated from the kept replicates.')

    if model == 'instrument':
        doc.heading(2, 'Step 2 - No correction with blanks or standards')
        doc.para('This run uses the instrument results with a quality check. The mean of the replicates is the concentration in '
                 'the measured solution (C = x̄), from the instrument\'s own calibration. No blank is subtracted.')
        doc.heading(2, 'Step 3 - Check of the standards and blanks')
        doc.para('The standards and the sample blanks measured before and after the samples are only checked. A standard of the '
                 f'result that reads more than {int(core.STANDARD_CHECK_TOLERANCE * 100)} % from its nominal value is marked '
                 '\u2020. A sample blank that reads more than the limit of the wavelength and more than 10 % of the result is '
                 'marked \u2021. The result may then be biased, and nothing is changed.')
        doc.heading(2, 'Step 4 - Concentration in the measured solution')
        doc.para('C = x̄ and s_C = s. A concentration above the highest standard is noted ("dilute and measure again").')
    else:
        _correction_formulas(doc, st, model, x_bar)

    doc.heading(2, 'Step 5 - Result in the sample')
    if solid:
        doc.math([_mt('Result') + _mt(' = ') + _mr('C') + _mt(' × ') + _mf(_mr('V'), _mr('m')) + _mt(' × ') + _mr('D')
                  , _mt('SD') + _mt(' = ') + _mv('s', 'C') + _mt(' × ') + _mf(_mr('V'), _mr('m')) + _mt(' × ') + _mr('D')],
                 'in mg/kg; V final volume (mL), m sample mass (g), D extra dilution')
        if dry:
            doc.math(_mv('m', 'dry') + _mt(' = ') + _mr('m') + _mt(' × ') + _md(_mt('1 − ') + _mf(_mt('moisture'), _mt('100'))),
                     'results on dry mass')
    else:
        doc.math([_mt('Result') + _mt(' = ') + _mr('C') + _mt(' × ') + _mr('D'),
                  _mt('SD') + _mt(' = ') + _mv('s', 'C') + _mt(' × ') + _mr('D')], 'in mg/L; D extra dilution')
    if unit not in ('mg/kg', 'mg/L'):
        factor = core.unit_choices(st.sample_type)[unit]
        doc.para(f'Results, SD and limits are reported in {unit}: the value in {"mg/kg" if solid else "mg/L"} × {explanations._n(factor)}.')

    doc.heading(2, 'Step 6 - Limit and rounding')
    limit = 'the limit (LOQ) of the wavelength from the method table'
    if solid and st.limit_policy == 'lab_stored':
        limit += ' (its mg/kg value)'
    elif solid:
        limit += ', converted with the sample\'s own V/m'
    if st.dilution_limit_policy == 'scale_with_dilution':
        limit += ', multiplied by the dilution D'
    doc.para(f'The result is compared with {limit}. A result below the limit is reported as "<limit" with SD "n/a". '
             'Rounding: below 10 three decimals, below 100 two, below 1000 one, otherwise none; the SD gets one more decimal. '
             'The rule is applied in mg/L or mg/kg; in another unit the decimals move with the unit (0.123 mg/L = 0.000123 g/L).')

    doc.heading(2, 'Choosing the wavelength')
    if st.channel_score == 'calibration':
        doc.lead('The calibration standards of the instrument (nominal level L, without the blank) are read back on the '
                 'instrument\'s own calibration line of each wavelength. The average error of a wavelength with N calibration '
                 'standards is')
        doc.math(_mt('error') + _mt(' = ') + _mf(_mt('1'), _mr('N')) + _mt(' Σ ')
                 + _mf(_md(_mt('read back') + _mt(' − ') + _mr('L'), '|', '|'), _mr('L')) + _mt(' × 100 %'), 'smaller is better')
        doc.para('The wavelength with the smallest average error is used, among those with all the calibration standards of the '
                 'element (and with a limit, when any wavelength has one). A wavelength without a value for more than half of '
                 'the samples, for example saturated in them, is not used when another one has values. An element without calibration standards in the '
                 'file is chosen with the check standards, as follows.')
    if st.channel_score != 'mg_l':
        doc.lead('For each wavelength of an element the error of the standards is averaged over the low and the high standard, '
                 'before and after the samples (N readings):')
        doc.math(_mt('score') + _mt(' = ') + _mf(_mt('1'), _mr('N')) + _mt(' Σ ')
                 + _mf(_md(_mr('S') + _mt(' − ') + _mr('L'), '|', '|'), _mr('L')) + _mt(' × 100 %'), 'smaller is better')
    else:
        doc.lead('For each wavelength of an element the error of the standards (mg/L) is averaged over the low and the high '
                 'standard, before and after the samples (N readings):')
        doc.math(_mt('score') + _mt(' = ') + _mf(_mt('1'), _mr('N')) + _mt(' Σ ')
                 + _md(_mr('S') + _mt(' − ') + _mr('L'), '|', '|') + _mt('  mg/L'), 'smaller is better')
    doc.para(f'The best preference-1 wavelength is used unless its score is more than {explanations._n(100 * st.relative_preference_tolerance)} % '
             'worse than the best preference-2 wavelength. Preference order and limits come from: '
             + core.METHOD_SOURCES.get(st.method_source, st.method_source) + '.')


def _calc_notes(r, rec, rsd_limit):
    notes = []
    if rec.get('stop'):
        notes.append('Not calculated: ' + rec['stop'])
    if rec.get('removed'):
        notes.append('Replicate removed')
    if 'HIGH_CORRECTED_RSD' in r.flags:
        notes.append(('RSD' if r.correction_model == 'instrument' else 'RSD after blank subtraction')
                     + f' > {explanations._n(core.CORRECTED_RSD_LIMIT)} %')
    if rec.get('above'):
        notes.append('Above highest standard')
    if any(f.startswith('BELOW_') for f in r.flags):
        notes.append('Below limit')
    names = {'SUMMARY_ONLY': 'Instrument mean only', 'MISSING_SD': 'No SD', 'REVIEW': 'Review',
             'ONE_STANDARD': 'Only the low standard usable'}
    for f in r.flags:
        if f in names:
            notes.append(names[f])
        elif f.startswith('MISSING_'):
            notes.append('No ' + f[8:] + ' in the method table')
    if 'STANDARD_OFF' in (getattr(r, 'marks', None) or []):
        notes.append(f'Standard more than {core.STANDARD_CHECK_TOLERANCE:.0%} off (\u2020)')
    if 'BLANK_OFF' in (getattr(r, 'marks', None) or []):
        notes.append('Sample blank not close to zero (\u2021)')
    if 'OTHER_WAVELENGTH' in r.flags and r.notes:
        notes.insert(0, next((n for n in r.notes if n.startswith('Calculated on ')), r.notes[0]))
    if r.dilution_note:
        notes.insert(0, r.dilution_note)
    if 'DILUTIONS_DIFFER' in r.flags:
        notes.extend(n for n in r.notes if n.startswith('The dilutions differ'))
    if 'OTHER_BLANK' in r.flags:
        notes.extend(n for n in r.notes if n.startswith('The standard blank ') and 'were corrected with' in n)
    other = next((n for n in r.notes if n.startswith('Another wavelength was not used')
                  or n.startswith(f'No other wavelength of {r.element} has usable standards')), '')
    if other:
        notes.append(other)
    return notes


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


def _limit_rule_text(st, solid):
    scaled = st.dilution_limit_policy == 'scale_with_dilution'
    if solid and st.limit_policy == 'lab_stored':                 # only in projects saved with the older rule
        return 'Fixed mg/kg value from the table (mg/L limit × 200)' + (' × dilution' if scaled else '')
    if solid:
        return 'LOQ (mg/L) × final volume (mL) ÷ mass (g) × dilution, for each sample'
    return 'LOQ × dilution' if scaled else 'LOQ, not multiplied by the dilution (older rule)'


def _check_table(doc, el, pct):
    """The wavelengths of an element with the errors of the check standards."""
    nterms = max([len(c['terms']) for c in el['channels']] + [0])
    heads = []
    for c in el['channels']:
        if len(c['terms']) == nterms and nterms:
            heads = [f'{explanations._n(t[0])} mg/L {("before" if k % 2 == 0 else "after")}' for k, t in enumerate(c['terms'])]
            break
    rows = [['Wavelength', 'Preference'] + (heads or ['Standards']) + ['Score' + (' (%)' if pct else ' (mg/L)'), 'Used']]
    fills = {}
    for c in el['channels']:
        cells = [c['channel'], str(c['preference'] or '-')]
        terms = [f'{t[2]:+.1f} %' if pct else f'{t[3]:.4g}' for t in c['terms']]
        cells += (terms + [''] * (len(heads) - len(terms))) if heads else ['incomplete']
        cells += [explanations._n(c['score'], 4) if c['score'] is not None else 'no score', 'yes' if c['chosen'] else '']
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
    rows = [['Wavelength'] + [f'{explanations._n(x)} mg/L reads' for x in levels] + ['Average error (%)', 'Used']]
    fills = {}
    for c in sorted(el['channels'], key=lambda c: (c['score'] is None, c['score'] or 0, c['channel'])):
        back = dict((lvl, value) for lvl, value in c['readback'])
        if c['chosen']:
            fills[len(rows)] = _DX_CHOSEN
        rows.append([c['channel']] + [explanations._n(back[x], 5) if x in back else '-' for x in levels]
                    + [explanations._n(c['score'], 3) if c['score'] is not None else 'no calibration',
                       '\u2605' if c['chosen'] else ''])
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
        counts[r.category] += 1
    std_checks = len(getattr(analysis, 'standard_checks', None) or [])
    method_shown = st.method if st.method and st.method != core.MASTER_NAME else 'not named in the file names'
    info = [['Run', run_name], ['Method', method_shown],
            ['Sample type', st.sample_type + (f' (reported on {"dry mass" if dry else "mass as weighed"})' if solid else '')],
            ['Unit', unit], ['Files', '; '.join(Path(p).name for p in project.source_paths)],
            ['Program', core.APP_NAME],
            ['Written', datetime.now().strftime('%d %B %Y, %H:%M')]]
    doc.heading(2, 'Run')
    doc.table(info, [2400, 9000], header=0, size=18)
    doc.heading(2, 'Rules used in this run')
    mean_sd = ("Instrument's mean and SD (recalculated only if a replicate was removed)"
               if st.statistics_basis == 'instrument_when_unfiltered' else 'Recalculated from the exported replicates')
    rules = [['Setting', 'Used in this run'],
             ['Standard correction', core.CORRECTION_MODELS.get(st.correction_model,
                                                               'One standard, Plasmatti asks when unclear')],
             ['Outlying replicates', core.REPLICATE_RULES.get(st.replicate_rule, st.replicate_rule) if st.auto_filter else 'Switched off'],
             ['Choosing the wavelength', core.channel_score_words(project, analysis)],
             ['Preference and limits from', core.METHOD_SOURCES.get(st.method_source, st.method_source)],
             ['Limits', _limit_rule_text(st, solid)],
             ['Mean and SD', mean_sd]]
    doc.table(rules, [3400, 8000], size=18)
    doc.heading(2, 'Overview')
    overview = [['', 'Number'],
                ['Results', str(len(analysis.results))]]
    overview += [[core.CATEGORY_LABELS[k], str(counts.get(k, 0))] for k in ('ok', 'below_limit', 'attention', 'blocked')]
    overview += [['Replicates removed', str(removed)], ['Above the highest standard', str(above)],
                 [f'Standards more than {int(core.STANDARD_CHECK_TOLERANCE * 100)} % from nominal', str(std_checks)]]
    doc.table(overview, [5000, 1600], size=18, align=['left', 'right'])
    doc.para([_dx_run('Second calculation: ', bold=True),
              'every number in this report was calculated again from the instrument values with a separate '
              'implementation of the formulas (outlier test, interpolation, blank subtraction, correction with the '
              'standards, conversion) and compared with the program\'s results. The choice of readings for each '
              'sample (which blanks, standards and drift readings bracket it) and the drift-solution factor are '
              f'taken from the program. Differences found: {len(checks)}.'])
    if checks:
        for line in checks[:50]:
            doc.para(_dx_run(line, color='C00000'), indent=567)

    # --- contents -----------------------------------------------------------------------------
    doc.heading(2, 'Contents')
    doc.para([_dx_link('formulas', '1  How each result is calculated')])
    doc.para([_dx_link('elements', '2  Results by element')])
    links = [_dx_link(f'el{i}', el['element']) for i, el in enumerate(model['elements'])]
    per = max(1, min(16, len(model["elements"])))
    if links:
        rows = [links[k:k + per] + [''] * (per - len(links[k:k + per])) for k in range(0, len(links), per)]
        doc.table(rows, [_DX_TEXT_W // per] * per, header=0, size=18, align=['center'] * per)
    doc.para([_dx_link('flagged', '3  Results to look at (flagged)')])
    doc.para(_dx_run('How to cite Plasmatti: ' + core.APP_CITATION_TEXT, italic=True, color='595959'))

    _calc_formulas(doc, st, solid, dry, unit)

    # --- per element ---------------------------------------------------------------------------
    flagged = []
    doc.heading(1, '2  Results by element', 'elements', page_break=True)
    doc.para('For each element: how the wavelength was chosen, the standards and blanks, one result written out in full, '
             'and every sample in a table. Struck-through replicates were removed. Shaded rows need attention '
             '(orange) or were not calculated (grey).')
    res_unit = unit
    first_el = True
    for i, el in enumerate(model['elements']):
        element, chosen = el['element'], el['chosen']
        doc.heading(2, f'{element}' + (f'  -  {chosen}' if chosen else '  -  no wavelength'), f'el{i}', page_break=not first_el)
        first_el = False
        # wavelength choice
        doc.heading(3, 'Choosing the wavelength')
        pct = st.channel_score != 'mg_l'
        on_calibration = el.get('basis') == 'calibration'
        if on_calibration:
            _readback_table(doc, el)
        if not on_calibration:
            _check_table(doc, el, pct)
        doc.para(el['sentence'])
        for text in el['spectral']:
            doc.para([_dx_run(text.split(': ', 1)[0] + ': ', bold=True), text.split(': ', 1)[1]])
        if not chosen:
            continue
        # standards and blanks
        doc.heading(3, 'Standards and blanks' + (' (checked only)' if st.correction_model == 'instrument' else ''))
        rows = [['Standard (mg/L)', 'When', 'Measurement', 'Name', 'Reading (mg/L)', 'Standard blank (mg/L)', 'S = reading − blank',
                 'vs nominal']]
        fills = {}
        for s in el['standards']:
            off = abs(s['pct']) > core.STANDARD_CHECK_TOLERANCE * 100
            if off:
                fills[len(rows)] = _DX_ATTENTION
            rows.append([explanations._n(s['level']), s['when'], str(s['seq']), s['name'],
                         explanations._n(s['raw']) if s['raw'] is not None else '-',
                         (f'{explanations._n(s["blank"])} (meas. {s["blank_seq"]})' if s['blank'] is not None else '-'),
                         explanations._n(s['S']), _DxRaw(_dx_run(f'{s["pct"]:+.1f} %', bold=off, size=16))])
        doc.table(rows, [1500, 900, 1200, 2600, 1600, 2300, 1900, 1200], size=16, fills=fills,
                  align=['right', 'left', 'center', 'left', 'right', 'right', 'right', 'right'])
        for text in el['standard_checks']:
            doc.para([_dx_run('Standard check: ', bold=True), text])
        if el['blanks']:
            doc.para([_dx_run('Sample blanks: ', bold=True),
                      '; '.join(f'measurement {s} = {explanations._n(v)} mg/L' if v is not None else f'measurement {s}: no value'
                                for s, v in el['blanks'])])
        doc.para([_dx_run('Limit of this wavelength: ', bold=True), el['limit']])
        # worked example
        ex = _calc_example(el['results'])
        if ex is not None:
            r, lines, rec = ex
            doc.heading(3, f'Worked example: {r.report_name}')
            for k, line in enumerate(lines):
                text = line.strip()
                if not text:
                    continue
                if k == 0:
                    doc.para(_dx_run(text, bold=True), keep_next=True)
                else:
                    doc.para(_dx_run(text, color='C00000') if text.startswith('CHECK') else text, style='Step')
        # every sample
        doc.heading(3, 'All samples')
        res_head = ('Result' + f' ({res_unit})')
        factor_head = '× V/m × D' if solid else 'D'
        rows = [['Sample', 'Meas.', 'Replicates (mg/L)', 'Replicate test', 'x̄ (mg/L)', 'Blank B', 'y = x̄ − B', 'Line used',
                 'C (mg/L)', factor_head, res_head, 'SD', 'Reported', 'Notes']]
        fills = {}
        for r, lines, rec in el['results']:
            vals = rec.get('values') or []
            rem = set(rec.get('removed') or [])
            reps = []
            for k, v in enumerate(vals):
                if k:
                    reps.append(_dx_run(', ', size=16))
                reps.append(_dx_run(f'{v:.4g}', size=16, strike=(k + 1) in rem, color='C00000' if (k + 1) in rem else None))
            notes = _calc_notes(r, rec, st.rsd_limit)
            name = r.report_name
            sample_cell = name
            if r.category in ('attention', 'blocked') or rec.get('above') or rec.get('removed'):
                anchor = f'res{len(flagged)}'
                sample_cell = doc.bookmark(anchor, _dx_run(name, size=16))
                flagged.append((anchor, element, r, notes))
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
                         _DxRaw(_dx_run(reported, bold=True, size=16)), '; '.join(notes)])
        doc.table(rows, [1500, 550, 2300, 1250, 950, 950, 950, 750, 950, 750, 950, 750, 1100, 1698], size=16, fills=fills,
                  align=['left', 'center', 'left', 'left'] + ['right'] * 3 + ['center'] + ['right'] * 5 + ['left'])

    # --- flagged -------------------------------------------------------------------------------
    doc.heading(1, '3  Results to look at (flagged)', 'flagged', page_break=True)
    if flagged:
        doc.para('Results that need attention, were not calculated, had a replicate removed or are above the highest standard. '
                 'Click a sample to go to its row.')
        rows = [['Element', 'Sample', 'Wavelength', 'Reported', 'Why']]
        for anchor, element, r, notes in flagged:
            rows.append([element, _dx_link(anchor, r.report_name), r.channel, r.reported, '; '.join(notes)])
        doc.table(rows, [1100, 2600, 2600, 1500, _DX_TEXT_W - 7800], size=17)
    else:
        doc.para('No result was flagged.')
    doc.save(path, f'Detailed explanations - {run_name}',
             [f'{core.APP_NAME}  |  Detailed explanations  |  {run_name}'])
    return checks
