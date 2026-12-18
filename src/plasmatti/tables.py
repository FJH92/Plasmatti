"""Reading XLS and XLSX workbooks without other libraries."""
from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from xml.etree import ElementTree as ET
import io
import re
import struct
import zipfile


# Read-only cell extraction for the historical laboratory exports.
#
# XLSX: standard-library XML/ZIP, cached formula values only.
# XLS: xlrd when installed; a bounded BIFF8 cached-cell reader otherwise.
# No macros, formulas, links or external commands are executed. This is NOT an
# Excel calculation engine; cached results must have been saved by the author.

MAX_SHEET_ROWS,MAX_SHEET_COLUMNS,MAX_SHEET_CELLS=1048576,16384,20_000_000
def _percent_format(code):
    """True for an Excel number format that shows a percentage (the % outside quotes and escapes)."""
    code=re.sub(r'"[^"]*"|\\.','',str(code or ''))
    return '%' in code
ERRORS={0:'#NULL!',7:'#DIV/0!',15:'#VALUE!',23:'#REF!',29:'#NAME?',36:'#NUM!',42:'#N/A',43:'#GETTING_DATA'}
@dataclass
class Sheet:
    """One worksheet read from an XLS or XLSX file: cell values by (row, column), formulas, size, and which
    cells Excel shows as percentages."""
    name: str
    cells: dict = field(default_factory=dict)
    formulas: dict = field(default_factory=dict)
    nrows: int = 0
    ncols: int = 0
    percent: set = field(default_factory=set)      # cells shown as a percentage in Excel (20 % is stored as 0.2)
    def put(self,r,c,v):
        """Store a value at (r, c), refusing cells outside Excel's limits and sheets far larger than their content."""
        # Excel's own limits (1,048,576 rows, 16,384 columns): a cell beyond them is a damaged file (V12)
        if not (0<=r<MAX_SHEET_ROWS and 0<=c<MAX_SHEET_COLUMNS):raise ValueError('Cell outside the limits of an Excel sheet: the file is damaged.')
        if v is None or v == '':return          # an empty (formatted) cell does not make the sheet larger
        self.nrows=max(self.nrows,r+1); self.ncols=max(self.ncols,c+1)
        self.cells[r,c]=v
        if self.nrows*self.ncols>MAX_SHEET_CELLS and len(self.cells)<self.nrows*self.ncols//1000:
            raise ValueError('The sheet is far larger than its content (a value far from the others): it is not read.')
    def cell(self,r,c,default=''):
        """The stored value at (r, c), or `default` for an empty cell."""
        return self.cells.get((r,c),default)
    def row(self,r):
        """The stored values of row r, one per column."""
        return [self.cell(r,c) for c in range(self.ncols)]
    def shown(self,r,c,default=''):
        """The value as Excel shows it: a percentage cell in percent (0.2 shown as 20 % gives 20) (F8)."""
        v=self.cells.get((r,c),default)
        if (r,c) in self.percent and isinstance(v,(int,float)) and not isinstance(v,bool):
            from decimal import Decimal
            return float(Decimal(repr(float(v)))*100)
        return v
    def shown_row(self,r):
        """The values of row r as Excel shows them (see shown)."""
        return [self.shown(r,c) for c in range(self.ncols)]
    def rows(self):
        """Every row of stored values, from the first."""
        for r in range(self.nrows):yield self.row(r)

def _u32(b,o=0):return struct.unpack_from('<I',b,o)[0]
def _u16(b,o=0):return struct.unpack_from('<H',b,o)[0]

def _ole_workbook(data):
    if data[:8]!=bytes.fromhex('D0CF11E0A1B11AE1'):raise ValueError('Not an OLE Excel workbook.')
    sec=1<<_u16(data,30); mini=1<<_u16(data,32)
    if sec not in (512,4096) or mini!=64:raise ValueError('Unsupported compound-document sector size.')
    count=len(data)//sec-1
    def sector(i):
        if not 0<=i<count:raise ValueError('Corrupt compound-document sector reference.')
        return data[(i+1)*sec:(i+2)*sec]
    difat=list(struct.unpack_from('<109I',data,76)); sid=_u32(data,68)
    seen=set()
    for _ in range(_u32(data,72)):
        if sid in seen:raise ValueError('Cyclic DIFAT.')
        seen.add(sid); chunk=sector(sid)
        difat.extend(struct.unpack('<'+str(sec//4-1)+'I',chunk[:-4]));sid=_u32(chunk,sec-4)
    fat=[]
    for i in [i for i in difat if i<0xFFFFFFFA][:_u32(data,44)]:
        fat.extend(struct.unpack('<'+str(sec//4)+'I',sector(i)))
    def chain(start,table,getter,limit):
        result=[];seen=set();sid=start
        while sid<0xFFFFFFFA:
            if sid in seen or sid>=len(table) or len(seen)>limit:raise ValueError('Corrupt or cyclic OLE chain.')
            seen.add(sid);result.append(getter(sid));sid=table[sid]
        return b''.join(result)
    directory=chain(_u32(data,48),fat,sector,count)
    root=None;entry=None
    for o in range(0,len(directory)-127,128):
        d=directory[o:o+128];n=_u16(d,64)
        if n<2 or n>64:continue
        name=d[:n-2].decode('utf-16le')
        if d[66]==5:root=d
        if d[66]==2 and name.lower() in ('workbook','book'):entry=d
    if entry is None:raise ValueError('OLE document has no Workbook/Book stream.')
    size=struct.unpack_from('<Q',entry,120)[0];start=_u32(entry,116)
    if size>=_u32(data,56):return chain(start,fat,sector,count)[:size]
    if root is None:raise ValueError('OLE mini-stream root missing.')
    pool=chain(_u32(root,116),fat,sector,count)
    mf=chain(_u32(data,60),fat,sector,count)
    minifat=list(struct.unpack('<'+str(len(mf)//4)+'I',mf))
    def ms(i):
        if (i+1)*mini>len(pool):raise ValueError('Corrupt mini-stream reference.')
        return pool[i*mini:(i+1)*mini]
    return chain(start,minifat,ms,len(minifat))[:size]

class _Segments:
    def __init__(self,segs):self.segs=segs;self.i=0;self.p=0
    def remaining(self):return len(self.segs[self.i])-self.p
    def next(self):
        self.i+=1;self.p=0
        if self.i>=len(self.segs):raise ValueError('Truncated BIFF string table.')
    def read(self,n):
        out=[]
        while n:
            if self.remaining()==0:self.next()
            k=min(n,self.remaining());out.append(self.segs[self.i][self.p:self.p+k]);self.p+=k;n-=k
        return b''.join(out)
    def string(self,short=False):
        n=int.from_bytes(self.read(1 if short else 2),'little');flags=self.read(1)[0]
        runs=int.from_bytes(self.read(2),'little') if flags&8 else 0
        ext=int.from_bytes(self.read(4),'little') if flags&4 else 0
        wide=bool(flags&1);parts=[]
        while n:
            if self.remaining()==0:
                self.next();wide=bool(self.read(1)[0]&1)
            width=2 if wide else 1
            k=min(n,self.remaining()//width)
            if k==0:raise ValueError('Unsupported split BIFF Unicode character.')
            parts.append(self.read(k*width).decode('utf-16le' if wide else 'latin1'));n-=k
        if runs:self.read(runs*4)
        if ext:self.read(ext)
        return ''.join(parts)

def _records(data):
    o=0
    while o+4<=len(data):
        ident,size=struct.unpack_from('<HH',data,o)
        if o+4+size>len(data):raise ValueError('Truncated BIFF record.')
        yield o,ident,data[o+4:o+4+size];o+=4+size

def _rk(n):
    if n&2:
        x=struct.unpack('<i',struct.pack('<I',n))[0]>>2
    else:x=struct.unpack('<d',struct.pack('<II',0,n&0xFFFFFFFC))[0]
    return x/100 if n&1 else x

def read_biff8(data):
    """Read an XLS workbook (BIFF8) without xlrd and return its sheets. Encrypted files are refused."""
    stream=_ole_workbook(data); recs=list(_records(stream));shared=[];bounds=[]
    if not recs or recs[0][1]!=0x809 or _u16(recs[0][2])!=0x600:
        raise ValueError('Fallback reader requires BIFF8. Install xlrd for older XLS files.')
    for i,(off,k,b) in enumerate(recs):
        if k==0x2F:raise ValueError('Encrypted XLS is unsupported.')
        if k==0x85:
            if b[5] != 0:continue # charts and macros are not worksheets
            bounds.append((_u32(b),_Segments([b[6:]]).string(short=True)))
        if k==0xFC:
            segs=[b];j=i+1
            while j<len(recs) and recs[j][1]==0x3C:segs.append(recs[j][2]);j+=1
            seg=_Segments(segs);seg.read(4);unique=int.from_bytes(seg.read(4),'little')
            if unique>5000000:raise ValueError('Unreasonably large shared-string count.')
            shared=[seg.string() for _ in range(unique)]
    formats={};xf_formats=[]
    for _,k,b in recs:
        if k==0x41E and len(b)>=5:
            try:formats[_u16(b)]=_Segments([b[2:]]).string()
            except Exception:pass
        elif k==0xE0 and len(b)>=4:xf_formats.append(_u16(b,2))
    percent_xf={i for i,f in enumerate(xf_formats) if f in (9,10) or _percent_format(formats.get(f,''))}
    byoffset={o:i for i,(o,k,b) in enumerate(recs)};sheets=[]
    for off,name in bounds:
        sh=Sheet(name);sheets.append(sh);pending=None
        if off not in byoffset:raise ValueError('Invalid worksheet offset.')
        for _,k,b in recs[byoffset[off]+1:]:
            if k==0x0A:break
            if k in (0xFD,0x203,0x27E,0x205,0x204,6):
                r,c=_u16(b),_u16(b,2)
                if k in (0x203,0x27E,6) and _u16(b,4) in percent_xf:sh.percent.add((r,c))
                if k==0xFD:v=shared[_u32(b,6)]
                elif k==0x203:v=struct.unpack_from('<d',b,6)[0]
                elif k==0x27E:v=_rk(_u32(b,6))
                elif k==0x205:v=ERRORS.get(b[6],'#ERROR!') if b[7] else bool(b[6])
                elif k==0x204:v=_Segments([b[6:]]).string()
                else:
                    sh.formulas[r,c]=b[22:22+_u16(b,20)].hex() if len(b)>=22 else ''
                    if b[12:14]==b'\xff\xff':
                        t=b[6];v=None
                        if t==0:pending=(r,c)
                        elif t==1:v=bool(b[8])
                        elif t==2:v=ERRORS.get(b[8],'#ERROR!')
                    else:v=struct.unpack_from('<d',b,6)[0]
                sh.put(r,c,v)
            elif k==0xBD:
                r,c=_u16(b),_u16(b,2)
                for o in range(4,len(b)-2,6):
                    if _u16(b,o) in percent_xf:sh.percent.add((r,c))
                    sh.put(r,c,_rk(_u32(b,o+2)));c+=1
            elif k==0x207 and pending is not None:
                sh.put(*pending,_Segments([b]).string());pending=None
    if not sheets:raise ValueError('No worksheets in XLS.')
    return sheets

N={'m':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
def _tag(t):return '{'+N['m']+'}'+t

def read_xlsx(data):
    """Read an XLSX workbook from its bytes and return its sheets, without evaluating formulas."""
    sheets=[]
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist())>512*1024*1024:raise ValueError('Workbook expanded size exceeds safety limit.')
        strings=[]
        if 'xl/sharedStrings.xml' in z.namelist():
            strings=[''.join(t.text or '' for t in x.iter(_tag('t')))
                     for x in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('m:si',N)]
        rels={x.attrib['Id']:x.attrib['Target'] for x in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
        percent_xf=set()
        if 'xl/styles.xml' in z.namelist():
            st=ET.fromstring(z.read('xl/styles.xml'))
            codes={int(x.attrib.get('numFmtId','-1')):x.attrib.get('formatCode','') for x in st.findall('m:numFmts/m:numFmt',N)}
            for i,x in enumerate(st.findall('m:cellXfs/m:xf',N)):
                fid=int(x.attrib.get('numFmtId','0'))
                if fid in (9,10) or _percent_format(codes.get(fid,'')):percent_xf.add(i)
        for node in ET.fromstring(z.read('xl/workbook.xml')).findall('m:sheets/m:sheet',N):
            rid=node.attrib['{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id']
            target=rels[rid];target=target.lstrip('/') if target.startswith('/') else 'xl/'+target
            sh=Sheet(node.attrib['name']);sheets.append(sh)
            tree=ET.fromstring(z.read(target))
            for c in tree.findall('.//m:sheetData/m:row/m:c',N):
                addr=c.attrib.get('r','');m=re.fullmatch(r'([A-Z]+)(\d+)',addr)
                if not m:raise ValueError('Cell address missing in XLSX.')
                col=0
                for ch in m[1]:col=col*26+ord(ch)-64
                r,col=int(m[2])-1,col-1;kind=c.attrib.get('t','n');v=c.find('m:v',N);f=c.find('m:f',N)
                if f is not None:sh.formulas[r,col]=f.text or ''
                if int(c.attrib.get('s','0') or 0) in percent_xf:sh.percent.add((r,col))
                if kind=='inlineStr':value=''.join(t.text or '' for t in c.iter(_tag('t')))
                elif v is None or v.text is None:value=None
                elif kind=='s':value=strings[int(v.text)]
                elif kind=='b':value=v.text=='1'
                elif kind in ('e','str','d'):value=v.text
                else:
                    try:value=float(v.text)
                    except ValueError:value=v.text
                sh.put(r,col,value)
    return sheets

def read_workbook(path):
    """Read an XLS or XLSX workbook from `path` and return its sheets.

    XLS files are read with xlrd when it is installed, otherwise with the built-in BIFF8 reader."""
    data=Path(path).read_bytes()
    if data[:2]==b'PK':return read_xlsx(data)
    if data[:8]==bytes.fromhex('D0CF11E0A1B11AE1'):
        try:import xlrd
        except ImportError:return read_biff8(data)
        try:book=xlrd.open_workbook(file_contents=data,on_demand=True,formatting_info=True)
        except Exception:book=xlrd.open_workbook(file_contents=data,on_demand=True)
        try:
            out=[]
            for raw in book.sheets():
                sh=Sheet(raw.name)
                for r in range(raw.nrows):
                    for c in range(raw.ncols):
                        val=raw.cell_value(r,c)
                        if raw.cell_type(r,c)==5:val=ERRORS.get(int(val),'#ERROR!')
                        try:
                            fmt=book.format_map[book.xf_list[raw.cell_xf_index(r,c)].format_key]
                            if fmt.format_key in (9,10) or _percent_format(fmt.format_str):sh.percent.add((r,c))
                        except Exception:pass
                        sh.put(r,c,val)
                out.append(sh)
            return out
        finally:book.release_resources()
    raise ValueError('File is not an XLS or XLSX workbook. Text/HTML exports need a separate importer.')
