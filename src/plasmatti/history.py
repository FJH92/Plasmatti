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
import os
import re
import shutil
import stat
import zipfile

from . import tables
from . import core
from . import importers
from . import methods
from . import identification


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


PROJECT_SCHEMA = 'plasmati-project-2'
LEGACY_SCHEMAS = ('plasmati-project-1',)
NOT_A_PROJECT = 'This is not a project file of Plasmatti. Choose a file whose name ends with ".plasmatti.json".'


def save_project(project, path):
    """Portable settings + cached source records. No pickle or code execution.

    Written to a temporary file first, then moved into place, so a failed save
    never leaves a truncated project.
    """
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
        notes.append(f'{where}: unrecognized saved field(s) preserved but not used: ' + ', '.join(sorted(unknown)))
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
    if Path(path).stat().st_size > 300_000_000:
        raise ValueError('The project file is too large.')
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        schema = data.get('schema')
    except (ValueError, AttributeError):
        raise ValueError(NOT_A_PROJECT) from None
    if schema not in (PROJECT_SCHEMA,) + LEGACY_SCHEMAS:
        raise ValueError(NOT_A_PROJECT)
    p = data.get('project')
    lists = {'readings': (list, 'measurements'), 'assignments': (dict, 'types of the solutions'), 'channels': (dict, 'wavelengths'),
             'settings': (dict, 'settings')}
    missing = [name for key, (kind, name) in lists.items() if not isinstance(p, dict) or not isinstance(p.get(key), kind)]
    if missing:
        raise ValueError(f'This project file is not complete: its {missing[0]} are missing.')
    notes = list(p.get('migration_notes', []))
    if schema in LEGACY_SCHEMAS:
        p = _migrate_v1(p, notes)
    if 'correction_model' not in (p.get('settings') or {}):
        # Saved by a development version: reopen with the rules it was calculated with, so its numbers do not change.
        p = dict(p, settings=dict(p.get('settings') or {}, correction_model='candidates', replicate_rule='dixon',
                                  channel_score='mg_l', method_source='method_table'))
        notes.append('This project was saved by an older version. It keeps the calculation rules of that time. You can change them in Step 4.')
    if (p.get('settings') or {}).get('replicate_rule') == 'lab_rsd':
        p = dict(p, settings=dict(p['settings'], replicate_rule='grubbs'))
        notes.append("This project was saved with another rule for outlying replicates. Now Grubbs' test is used, so other replicates can be "
                     'removed.')
    extra = dict(p.get('extra_fields', {}) or {})
    top = {f.name for f in fields(core.Project)}
    unknown_top = {k: v for k, v in p.items() if k not in top}
    if unknown_top:
        extra['project'] = unknown_top
        notes.append('These saved values are not used by this version: ' + ', '.join(sorted(unknown_top)))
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
    if not result.automatic_run.get('legacy_pending'):
        changed = identification.keep_saved_standards(result)
        if changed:
            result.migration_notes.append(
                'Your saved standards have other concentrations now than in this project: ' + ', '.join(changed) + '. The project '
                'keeps its own concentrations, so its results do not change. To use the new ones, change the standard in Step 2.')
    return result
