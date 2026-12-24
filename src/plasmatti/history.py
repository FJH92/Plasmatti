"""Browsing an archive of earlier runs without combining separate runs."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
from dataclasses import dataclass
from dataclasses import fields
from pathlib import Path
from pathlib import PurePosixPath
import csv
import json
import math
import os
import re
import shutil
import stat
import zipfile

from . import tables
from . import core
from . import importers
from . import methods


# Read an entire history without combining separate analytical runs.
#
# ZIP members are copied only after selection, never extractall(). Archives are
# inputs, not executable projects. Excel formulae/macros are never executed.

SUPPORTED={'.csv','.pdf','.xls','.xlsx'}

def substantive(name):
    """True for a file name that is not a system file (macOS resource files, Office lock files)."""
    return not any(p.startswith(('._','~$')) or p in ('__MACOSX','.DS_Store') for p in PurePosixPath(name).parts)

def safe_member(name):
    """The path of a ZIP member, refusing absolute paths, ".." and drive letters (raises ValueError)."""
    p=PurePosixPath(name.replace('\\','/'))
    if p.is_absolute() or '..' in p.parts or any(':' in x for x in p.parts):
        raise ValueError(f'Unsafe ZIP path: {name!r}')
    return p

@dataclass
class RunFolder:
    """One run folder found in a ZIP file or directory: its path, its input files, their size, and nearby
    report files that are kept as references, not imported."""
    path:str
    files:list
    size_bytes:int=0
    references:list=None
    def __post_init__(self):
        if self.references is None:self.references=[]
    @property
    def label(self):
        """The folder path with its number of files, for lists."""
        return f'{self.path}  [{len(self.files)} files]'


def index_history(path):
    """Return single-run folders; documentation/master tables are not runs."""
    path=Path(path);bydir=defaultdict(list);sizes={};allfiles=[]
    if path.is_file() and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.is_dir() or not substantive(info.filename):continue
                safe_member(info.filename)
                if Path(info.filename).suffix.lower() in SUPPORTED:
                    allfiles.append(info.filename);sizes[info.filename]=info.file_size
                    bydir[str(PurePosixPath(info.filename).parent)].append(info.filename)
    elif path.is_dir():
        for file in path.rglob('*'):
            rel=file.relative_to(path).as_posix()
            if file.is_file() and not file.is_symlink() and substantive(rel) and file.suffix.lower() in SUPPORTED:
                allfiles.append(rel);sizes[rel]=file.stat().st_size;bydir[str(PurePosixPath(rel).parent)].append(rel)
    else:raise ValueError('Choose a history ZIP or extracted history folder.')
    out=[]
    for folder,files in bydir.items():
        if 'detection limits' in folder.lower():continue
        sources=[x for x in files if re.search(r'replicat|\bavg\b|avg\+|average',Path(x).stem,re.I)]
        if not sources and not (re.match(r'20\d{2}[.\-_ ]\d{2}',Path(folder).name) and any(Path(x).suffix.lower() in ('.xls','.pdf','.csv') for x in files)):continue
        date=re.search(r'(20\d{2})[.\-_ ](\d{2})[.\-_ ](\d{2})',Path(folder).name)
        refs=[]
        if date:
            ds='.'.join(date.groups());parent=PurePosixPath(folder).parent
            refs=[x for x in allfiles if PurePosixPath(x).parent==parent and Path(x).name.startswith(ds)
                  and 'result' in Path(x).stem.lower()]
        out.append(RunFolder(folder,sorted(files),sum(sizes[x] for x in files),sorted(refs)))
    return sorted(out,key=lambda r:r.path,reverse=True)


def materialize_run(archive,run:RunFolder,destination,max_bytes=1_000_000_000):
    """Extract ONLY run inputs. Nearby final reports are references, not imports."""
    archive=Path(archive);destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    if archive.is_dir():return [str(archive/x) for x in run.files]
    total=0;out=[]
    with zipfile.ZipFile(archive) as z:
        for name in run.files:
            rel=safe_member(name);info=z.getinfo(name)
            if stat.S_ISLNK(info.external_attr>>16):raise ValueError('ZIP symbolic links are not accepted.')
            total+=info.file_size
            if total>max_bytes:raise ValueError('Selected run exceeds extraction size limit.')
            target=destination.joinpath(*rel.parts)
            if not target.resolve().is_relative_to(destination.resolve()):raise ValueError('Unsafe extraction target.')
            target.parent.mkdir(parents=True,exist_ok=True)
            # Exclusive creation avoids overwriting a pre-existing filesystem link.
            with z.open(info) as src, target.open('xb') as dst:shutil.copyfileobj(src,dst)
            out.append(str(target))
    return out


def manual_calculation_rows(path):
    """Read an edited AVG calculation workbook, without evaluating formulas.

    Compare two different things separately:
    A. stored raw/blank/% correction -> cached final cell (arithmetic audit);
    B. complete automatic Plasmatti result -> that historical cached cell.
    Historical overrides, earlier rules and rounding make B nontrivial.
    """
    sh=next((s for s in tables.read_workbook(path) if importers.normalized_name(s.name)=='results'),None)
    if sh is None:raise ValueError('No Results sheet in this edited AVG workbook.')
    selected={};header=None
    for r in range(min(10,sh.nrows)):
        for c in range(sh.ncols-2):
            try:ch=importers.canonical_channel(sh.cell(r,c),allow_unknown=False)
            except ValueError:continue
            hints=' '.join(str(sh.cell(rr,c+1)) for rr in (r,r+1))
            hints2=' '.join(str(sh.cell(rr,c+2)) for rr in (r,r+1))
            if re.search('blank.*corr',hints,re.I) and re.search('std.*corr|standard.*corr',hints2,re.I):
                selected[c]=ch;header=r
        if selected:break
    if not selected:raise ValueError('No selected channel followed by blank and standard correction columns.')
    # Initial raw sample block ends at its first blank-name row.
    start=header+2;rawrows=[]
    for r in range(start,sh.nrows):
        name=str(sh.cell(r,0)).strip()
        if not name:break
        rawrows.append((r,name))
    out=[]
    for r,name in rawrows:
        # The earliest later occurrence of the exact sample label after the raw
        # block is the first correction block. Do not use the rounded duplicate.
        later=[rr for rr in range(rawrows[-1][0]+1,sh.nrows)
               if str(sh.cell(rr,0)).strip()==name]
        if not later:continue
        target=later[0]
        for c,ch in selected.items():
            vals=[importers.optional_number(sh.cell(rr,cc)) for rr,cc in ((r,c),(r,c+1),(r,c+2),(target,c))]
            raw,blank,error,final=vals
            if None in vals or abs(1+error/100)<1e-12:continue
            recomputed=(raw-blank)/(1+error/100)
            out.append(dict(sample=name,channel=ch,element=ch.split()[0],raw=raw,blank=blank,error_percent=error,
                            stored_corrected=final,recomputed=recomputed,arithmetic_delta=recomputed-final,
                            raw_row=r+1,corrected_row=target+1,column=c+1,source=Path(path).name))
    return out


def compare_manual(project,analysis,manual_path):
    """Exact identity comparison; no rounding-to-match, hidden overrides or fuzzy names."""
    rows=manual_calculation_rows(manual_path)
    candidates=defaultdict(list)
    for r in analysis.results:candidates[(importers.normalized_name(r.sample_id),r.element)].append(r)
    for item in rows:
        rr=candidates.get((importers.normalized_name(item['sample']),item['element']),[])
        item.update(software_corrected=None,software_delta=None,comparison='unmatched sample',software_channel='')
        if len(rr)>1:item['comparison']='ambiguous repeated sample identity';continue
        if len(rr)!=1:continue
        r=rr[0];item['software_channel']=r.channel
        item['software_corrected']=r.corrected_mean_mg_l
        why=[]
        if r.channel!=item['channel']:why.append('channel selection differs')
        if r.channel==item['channel'] and math.isfinite(r.original_mean) and not math.isclose(r.original_mean,item['raw'],rel_tol=1e-8,abs_tol=1e-8):why.append('historical raw value differs / may have been edited')
        if r.rejected_indices:why.append('replicate filtering applied')
        if r.corrected_mean_mg_l is not None:
            delta=r.corrected_mean_mg_l-item['stored_corrected'];item['software_delta']=delta
            if not why:why.append('numeric match' if abs(delta)<=1e-10 else 'correction/rounding difference')
        else:why.append(r.status)
        item['comparison']='; '.join(why)
    return rows


def save_comparison(rows,path):
    """Write the rows of a comparison with a historical workbook to a CSV file, with the citation as the last row."""
    if not rows:raise ValueError('No matched calculation cells in historical workbook.')
    with open(path,'w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
        csv.writer(f).writerows([[], ['How to cite Plasmatti', core.APP_CITATION_TEXT]])   # G1


PROJECT_SCHEMA = 'plasmati-project-2'
LEGACY_SCHEMAS = ('plasmati-project-1',)


def save_project(project, path):
    """Portable settings + cached source records. No pickle or code execution.

    Written to a temporary file first, then moved into place, so a failed save
    never leaves a truncated project.
    """
    pass
    data = {'schema': PROJECT_SCHEMA, 'app_version': core.APP_VERSION, 'citation': core.APP_CITATION_TEXT,
            'project': asdict(project)}
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)
    target = Path(path)
    tmp = target.with_name(target.name + '.tmp')
    tmp.write_text(text, encoding='utf-8')
    os.replace(tmp, target)


def _build(cls, data, where, extra, notes):
    """Construct a dataclass; unknown keys are preserved in ``extra`` with a note (never silently dropped)."""
    names = {f.name for f in fields(cls)}
    known = {k: v for k, v in data.items() if k in names}
    unknown = {k: v for k, v in data.items() if k not in names}
    if unknown:
        extra[where] = unknown
        notes.append(f'{where}: unrecognised saved field(s) preserved but not used: ' + ', '.join(sorted(unknown)))
    return cls(**known)


def _migrate_v1(p, notes):
    """plasmati-project-1 -> plasmati-project-2 (development-build project files)."""
    moved = 0
    for a in p.get('assignments', {}).values():
        if a.pop('dilution_suggestion_shown', None) is not None:
            moved += 1
        a.setdefault('preparation_source', '')
    notes.append('Migrated from a development-version project: the "dilution suggestion shown" display flag was removed; '
                 'saved preparation values are retained but must be confirmed once (their origin was not recorded).')
    settings = p.setdefault('settings', {})
    settings.setdefault('sample_type_source', '')
    if any((a.get('moisture_pct') is not None) for a in p.get('assignments', {}).values()
           if a.get('role') == 'Sample') and settings.get('sample_type') == 'Solid':
        settings['reporting_basis'] = 'dry'
        notes.append('Moisture values were saved; that version applied them automatically, so dry-basis reporting is selected '
                     'to keep the saved calculation unchanged. Change the basis in Preparation if as-weighed was intended.')
    else:
        settings.setdefault('reporting_basis', 'as_weighed')
    method_markers = ('Method source issue', 'Method snapshot', 'METHOD REVIEW', 'METHOD RECOGNITION', 'No verified method')
    warnings = p.get('source_warnings', [])
    p['method_notes'] = [w for w in warnings if w.startswith(method_markers)]
    p['source_warnings'] = [w for w in warnings if not w.startswith(method_markers)]
    return p


def load_project(path):
    """Open a project file (docs/project_file.md) and return the Project.

    Files of older layouts are converted, and unknown fields are kept in `extra_fields`; what was changed is
    written to `migration_notes`. No code is run from the file."""
    pass
    if Path(path).stat().st_size > 300_000_000:
        raise ValueError('Project file is too large.')
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    schema = data.get('schema')
    if schema not in (PROJECT_SCHEMA,) + LEGACY_SCHEMAS:
        raise ValueError('Unknown project file schema.')
    p = data['project']
    notes = list(p.get('migration_notes', []))
    if schema in LEGACY_SCHEMAS:
        p = _migrate_v1(p, notes)
    if 'correction_model' not in (p.get('settings') or {}):
        # Saved by a development version: reopen with the rules it was calculated with, so its numbers do not change.
        p = dict(p, settings=dict(p.get('settings') or {}, correction_model='candidates', replicate_rule='dixon',
                                  channel_score='mg_l', method_source='method_table'))
        notes.append('Saved by a development version of Plasmatti: reopened with the calculation rules of that time '
                     "(one standard chosen per result, wavelength score in mg/L, the run's own method table) and "
                     "Dixon's Q test for replicates. Change them in Calculation rules if wanted.")
    if (p.get('settings') or {}).get('replicate_rule') == 'lab_rsd':
        p = dict(p, settings=dict(p['settings'], replicate_rule='grubbs'))
        notes.append("Saved with an RSD rule for replicates, which is not part of this version: "
                     "Grubbs' test is used, so removed replicates can differ.")
    extra = dict(p.get('extra_fields', {}) or {})
    top = {f.name for f in fields(core.Project)}
    unknown_top = {k: v for k, v in p.items() if k not in top}
    if unknown_top:
        extra['project'] = unknown_top
        notes.append('project: unrecognised saved field(s) preserved but not used: ' + ', '.join(sorted(unknown_top)))
    result = core.Project(
        readings=[_build(core.Reading, x, 'readings', extra, notes) for x in p['readings']],
        assignments={int(k): _build(core.Assignment, v, 'assignments', extra, notes) for k, v in p['assignments'].items()},
        channels={k: _build(core.ChannelSetting, v, 'channels', extra, notes) for k, v in p['channels'].items()},
        settings=_build(core.RunSettings, p['settings'], 'settings', extra, notes),
        source_paths=p.get('source_paths', []), demo=p.get('demo', False),
        source_warnings=p.get('source_warnings', []),
        source_manifest=p.get('source_manifest', []),
        method_recognition=p.get('method_recognition', {}),
        standards_recognition=p.get('standards_recognition', {}),
        automatic_run=p.get('automatic_run', {'legacy_pending': True}),
        method_notes=p.get('method_notes', []),
        method_element_order=p.get('method_element_order', []),
        source_comparison=p.get('source_comparison', {}),
        decision_log=p.get('decision_log', []),
        migration_notes=list(dict.fromkeys(notes)),
        extra_fields=extra,
    )
    core._reading_lookup(result.readings)
    if methods.remove_example_limits(result):
        result.migration_notes.append(
            'This project was saved with the example limits of the built-in limit table, which are not valid for your '
            'instrument. They were removed, so the results have no reporting limit now. You can add your own limit table '
            'in step 4.')
    return result


def final_report_rows(path):
    """Read a final report XLS file with paired avg./stdev. columns.

    Only labelled units and element columns are accepted. Blank template cells
    are kept explicitly as 'unfilled', never converted to concentrations of zero.
    No optical channel is inferred from the final-report element label.
    """
    results=[]
    for sh in tables.read_workbook(path):
        for header in range(min(sh.nrows,12)):
            names=[c for c,v in enumerate(sh.row(header)) if str(v).strip().casefold()=='sample']
            if not names:continue
            name_col=names[0];columns=[]
            for c in range(name_col+1,sh.ncols):
                if str(sh.cell(header,c)).strip().casefold() not in ('avg.','avg','average'):continue
                el=str(sh.cell(header-2,c)).strip() if header>=2 else ''
                unit=re.sub(r'[\s()]','',str(sh.cell(header-1,c))).lower() if header else ''
                if not re.fullmatch(r'[A-Z][a-z]?',el) or unit not in ('mg/l','mg/kg','mg/100g'):continue
                columns.append((c,el,{'mg/l':'mg/L','mg/kg':'mg/kg','mg/100g':'mg/100g'}[unit]))
            if not columns:continue
            for row in range(header+1,sh.nrows):
                sample=str(sh.cell(row,name_col)).strip()
                if not sample or re.search(r'LOQ\s*:|LOD\s*:|limit of|detection limit',sample,re.I):continue
                for c,el,unit in columns:
                    raw=sh.cell(row,c);sd=sh.cell(row,c+1);value=importers.optional_number(raw)
                    censored=re.fullmatch(r'\s*<\s*([\d.,+eE-]+)\s*',str(raw))
                    state='number' if value is not None else 'below_limit' if censored else 'unfilled' if str(raw).strip()=='' else 'text'
                    results.append(dict(sample=sample,element=el,units=unit,original_text=str(raw),value=value,
                        report_state=state,limit=importers.optional_number(censored[1]) if censored else None,
                        sd=importers.optional_number(sd),sd_text=str(sd),source=Path(path).name,sheet=sh.name,row=row+1,column=c+1))
            break
    if not results:raise ValueError('Final report has no recognized Sample / element / avg. / stdev. / unit header.')
    return results


def compare_final_report(analysis,path):
    """Compare the results with a historical final report workbook, cell by cell.

    Returns one row per report cell with the program's value, the difference and what kind of agreement or
    difference it is."""
    rows=final_report_rows(path);book=defaultdict(list)
    for r in analysis.results:book[(importers.normalized_name(r.report_name),r.element,r.units)].append(r)
    for item in rows:
        rr=book.get((importers.normalized_name(item['sample']),item['element'],item['units']),[])
        item.update(software_value=None,software_sd=None,software_limit=None,value_delta=None,sd_delta=None,comparison='unmatched identity/unit')
        if item['report_state']=='unfilled':item['comparison']='historical report cell unfilled';continue
        if len(rr)!=1:
            if len(rr)>1:item['comparison']='ambiguous repeated report identity'
            continue
        r=rr[0];item.update(software_value=r.report_value,software_sd=r.report_sd,software_limit=r.dl)
        if 'BLOCKED' in r.flags:item['comparison']='automatic result BLOCKED';continue
        if item['report_state']=='below_limit':
            same_limit=item['limit'] is not None and r.dl is not None and math.isclose(item['limit'],r.dl,rel_tol=1e-9,abs_tol=1e-12)
            item['comparison']='censor and limit agree' if same_limit and any(f.startswith('BELOW_') for f in r.flags) else 'censor / reporting limit differs'
        elif item['value'] is not None and r.report_value is not None:
            item['value_delta']=r.report_value-item['value']
            item['comparison']='numeric result agrees' if abs(item['value_delta'])<=1e-10 else 'numeric / rounding / processing difference'
            if item['sd'] is not None and r.report_sd is not None:item['sd_delta']=r.report_sd-item['sd']
        else:item['comparison']='historical nonnumeric result requires review'
    return rows
