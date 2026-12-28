"""The command line: analyze, history and methods."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import argparse
import json
import sys
import tempfile

from . import calibration
from . import core
from . import methods
from . import winlab_db
from . import vendor_exports
from . import importers
from . import preparation
from . import dissolution_files
from . import identification
from . import history
from . import workbooks
from . import wording


# Headless processing, history browsing and comparison entry point.
#
# The CLI applies the same identification gate and the same preparation rules
# as the desktop application. Exit codes: 0 = exported, 2 = exported but some
# results are BLOCKED, 1 = error (nothing exported).


def build_parser():
    """The argument parser of the command line: the commands history, methods and analyze."""
    parser = argparse.ArgumentParser(description=f'Plasmatti {core.APP_VERSION} - one-run ICP-OES post-processing.')
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('history', help='List distinct run folders in ZIP or directory')
    p.add_argument('archive')
    p.add_argument('--contains', default='')
    p = sub.add_parser('methods', help='List the methods of the library in use')
    p.add_argument('--contains', default='')
    p = sub.add_parser('library', help="Show which method library is used, or make the laboratory's own from a limit table")
    p.add_argument('--make', metavar='TABLE', help='Limit table (XLS, XLSX or CSV) from which the own library file is made')
    p.add_argument('--out', help='Where to write the library file (default: the own library file in the settings folder)')
    p = sub.add_parser('analyze', help='Process one run folder, saved project, or a selected ZIP run')
    p.add_argument('input', nargs='?', help='Single run folder or .plasmati.json project')
    p.add_argument('--archive')
    p.add_argument('--run', help='Exact run path from the history command')
    p.add_argument('--demo', action='store_true', help='Use the invented demo session (dilutions from the sample names accepted).')
    p.add_argument('--replicates', nargs='+', help='One replicate CSV or PDF (given both, the CSV is used and the PDF is not read), the instrument database (results.mdb), an Agilent ICP Expert worksheet (.esws), or the export of another instrument')
    p.add_argument('--day', help='Day to import from the instrument database: its name ("02122026 - Name") or date (02.12.2026)')
    p.add_argument('--unit', choices=[u for u, _ in vendor_exports.UNITS_TO_CHOOSE],
                   help='Unit of the concentrations, for an export of another instrument that gives none')
    p.add_argument('--autosampler', help='Autosampler XLS, XLSX, or CSV mapping')
    p.add_argument('--output', required=True, help='Folder in which a new, uniquely named output folder is created')
    p.add_argument('--method', help='Exact bundled method label or XLS/XLSX/CSV method file (complete replacement)')
    p.add_argument('--no-filter', action='store_true')
    p.add_argument('--outlier-test', choices=sorted(core.REPLICATE_RULES),
                   help="Test for outlying replicates: grubbs (Grubbs' test, default) or dixon (Dixon's Q test), both at 95 %%")
    p.add_argument('--correction', choices=sorted(core.CORRECTION_MODELS),
                   help='two_point: calibration line through the blank, the low and the high standard (default); single_standard: '
                        'one standard, chosen by the size of the reading; instrument: no correction, the blanks and standards are '
                        'only checked')
    p.add_argument('--wavelength-choice', choices=sorted(core.CHANNEL_SCORES),
                   help='calibration: calibration standards read back on the calibration line (default; needs the instrument '
                        'database); percent or mg_l: standards measured with the samples')
    g = p.add_argument_group('sample preparation (required unless already established)')
    g.add_argument('--sample-type', choices=['Liquid', 'Solid', 'Solid calibrated'],
                   help='Confirm the sample type ("Solid calibrated": calibrated with solid standards, results already in the solid)')
    g.add_argument('--dry-basis', action='store_true', help='Report solids on a dry basis (needs moisture per sample)')
    g.add_argument('--sample-info', help='Preparation table (CSV/TSV/XLSX): Sequence or Sample, Report name, Include, '
                                       'Dilution, Mass (g), Volume (mL), Moisture (%%)')
    g.add_argument('--decimal', choices=['auto', 'dot', 'comma'], default='auto',
                   help='Decimal mark in the files of --dissolution and --sample-info, and in the export of another instrument when its '
                        'numbers are not clear (default: found from the numbers)')
    g.add_argument('--dissolution', help='Dissolution file (XLS/XLSX/CSV) with the weighed mass of each solid sample; '
                                         'the final volume may be a column or written once, for example "to 50 ml"')
    g.add_argument('--accept-dilution-suggestions', action='store_true', help='Use dilutions suggested by names such as "1:10"')
    g.add_argument('--confirm-preparation', action='store_true',
                   help='Confirm the remaining preparation values as shown (e.g. no additional dilution)')
    p.add_argument('--regime', action='append', default=[], metavar='SEQ:ELEMENT:low|high',
                   help='Recorded low/high standard decision for an ambiguous result (repeatable)')
    p.add_argument('--exclude-replicates', action='append', default=[], metavar='SEQ:CHANNEL:N[,N]:REASON',
                   help='Exclude replicates of a sample by hand (numbers from 1), with a reason; this replaces the outlier test '
                        'for that result. CHANNEL as in the project, for example "Ca 317.933 axial".')
    p.add_argument('--save-project', action='store_true', help='(Always done; kept for compatibility)')
    p.add_argument('--extra-files', action='store_true', help='Also write Results.csv and Audit.json')
    p.add_argument('--method-column-view', choices=['axial', 'radial', 'unknown'],
                   help='Answer for a method limits-file column that does not say axial or radial (e.g. "Mn 257.61")')
    p.add_argument('--confirm-method-discrepancy', action='store_true', help='Explicitly acknowledge a REVIEW_APPLIED method discrepancy')
    p.add_argument('--avg-stdev', help='AVG+STDEV workbook of the same run (cross-check only; found automatically if beside the replicates)')
    p.add_argument('--no-summary-check', action='store_true', help='Do not look for an AVG+STDEV workbook beside the replicates')
    p.add_argument('--acknowledge-source-discrepancy', action='store_true', help='Continue with discrepant optional sources for review only')
    p.add_argument('--confirm-blocks', action='store_true', help='Confirm the blocks of samples Plasmatti found (asked when there is more than one)')
    p.add_argument('--confirm-design', action='store_true', help='Continue with one sample blank, with standards on one side of the samples, or without a standard for some elements')
    p.add_argument('--unusual-blanks', choices=('use', 'leave-out'), help='What to do with a blank that failed or is very different from the other blanks')
    return parser


def cli_main(argv=None):
    """Run one command of the command line (history, methods or analyze) and return the exit code.

    analyze imports a run (or the demo, or a saved project), applies the preparation given on the command
    line, calculates the results and writes the outputs to a new folder. It stops with a message when a
    question is left open."""
    args = build_parser().parse_args(argv)
    if args.command == 'history':
        for run in history.index_history(args.archive):
            if args.contains.lower() in run.path.lower():
                print(run.path)
        return 0
    if args.command == 'library':
        if args.make:
            print(f'Written: {methods.make_library(args.make, args.out)}')
            return 0
        own = methods.own_library_file()
        print(f'Own library file: {own} ' + ('(used)' if own.is_file() else '(none; the results have no reporting limits. Only the demos use the built-in example limits)'))
        return 0
    if args.command == 'methods':
        for m in methods.load_library()['methods']:
            if args.contains.lower() in m['label'].lower():
                print(f'{m["label"]}\t{len(m["channels"])} channels\t{m["source"]}')
        return 0
    with tempfile.TemporaryDirectory(prefix='plasmati_cli_') as tmp:
        project = None
        paths = None
        autosampler = None
        saved_project = False
        if args.demo:
            project = identification.load_demo(prepared=True)
        elif args.replicates:
            # Nothing is looked for beside the instrument database: its folder is not a run folder.
            found = ({'autosampler': '', 'summary': '', 'notes': []}
                     if any(winlab_db.is_instrument_database(x) for x in args.replicates) else importers.discover_run_files(args.replicates))
            autosampler = args.autosampler or found['autosampler']
            paths = list(args.replicates) + ([autosampler] if autosampler else [])
            summary = args.avg_stdev or ('' if args.no_summary_check else found['summary'])
            if summary:
                paths.append(summary)
            for note in found['notes']:
                print('Found: ' + note, file=sys.stderr)
        elif args.archive:
            matches = [r for r in history.index_history(args.archive) if r.path == args.run]
            if len(matches) != 1:
                raise ValueError('Specify one exact --run path returned by history. Runs are never pooled.')
            paths = history.materialize_run(args.archive, matches[0], tmp)
        elif args.input and args.input.endswith('.json'):
            project = history.load_project(args.input)
            saved_project = True
        elif args.input and Path(args.input).is_dir():
            paths = [str(p) for p in Path(args.input).iterdir() if p.is_file()]
        else:
            raise ValueError('Provide a run folder, project JSON, --demo, or --archive with --run.')
        if project is None:
            details = {}
            mdb = [x for x in paths if winlab_db.is_instrument_database(x)]
            session = winlab_db.find_session(mdb[0], args.day) if mdb and args.day else None
            def load(decimal=None):
                return importers.load_files(paths, autosampler_path=autosampler, details=details, session=session, unit=args.unit,
                                            decimal=decimal)
            try:
                try:
                    readings, notes = load()
                except vendor_exports.VendorDecimalUnclear as exc:
                    if args.decimal == 'auto':
                        raise ValueError(f'{exc} Or give the decimal mark with --decimal.') from None
                    readings, notes = load(args.decimal)
            except vendor_exports.VendorUnitMissing as exc:
                raise ValueError(f'{exc} Give the unit with --unit.') from None
            if args.unit and not details.get('export_profile'):
                raise ValueError('--unit is only for the export of another instrument\'s software. PerkinElmer files and '
                                 'Plasmatti\'s own CSV format have a fixed unit.')
            importers.check_sample_names(readings, bool(autosampler))
            project = core.make_project(readings, paths, False, notes, source_comparison=details)
        if args.method:
            if Path(args.method).is_file():
                methods.import_method_file(project, args.method)
            else:
                lib = methods.load_library()
                if lib.get('example_table') and not methods.of_demo(project):
                    raise ValueError('The built-in limit table holds example values and is used only for the demos. Give the '
                                     'file of your own limit table with --method.')
                ms = [m for m in lib['methods'] if methods.method_key(m['label']) == methods.method_key(args.method)]
                if len(ms) != 1:
                    raise ValueError('Method name is not uniquely matched; list available methods first.')
                methods.apply_method(project, ms[0], message='CLI --method explicitly selected by the user.')
        st = project.settings
        if not saved_project:
            # a new run gets the default rules; a saved project keeps the rules saved with it (V9)
            st.limit_policy, st.dilution_limit_policy = 'sample_specific', 'scale_with_dilution'
            st.statistics_basis = 'instrument_when_unfiltered'
        if args.outlier_test:
            st.replicate_rule = args.outlier_test
        if args.no_filter:
            st.auto_filter = False
        if args.correction:
            st.correction_model = args.correction
        if args.wavelength_choice:
            st.channel_score = args.wavelength_choice
        report = identification.inspect_run(project)
        if args.method_column_view:
            for item in identification.view_columns(project):
                if item['answer'] is None and item['open']:
                    identification.answer_view_column(project, item['key'], args.method_column_view, 'CLI --method-column-view')
        if args.confirm_method_discrepancy:
            identification.acknowledge_method(project, 'CLI --confirm-method-discrepancy')
        if args.acknowledge_source_discrepancy:
            identification.acknowledge_source(project, report['source_token'], 'CLI --acknowledge-source-discrepancy')
        report = identification.inspect_run(project)
        if args.unusual_blanks:
            for _ in project.assignments:               # one blank at a time: the others are compared again without it
                item = next((i for i in report['issues'] if i['kind'] == 'blank'), None)
                if item is None:
                    break
                identification.answer_blank(project, item['sequences'][0], item['token'], args.unusual_blanks == 'use', 'CLI --unusual-blanks')
                report = identification.inspect_run(project)
        if args.confirm_blocks:                         # after the blanks: leaving one out changes the blocks
            identification.acknowledge_blocks(project, identification.blocks_token(project), 'CLI --confirm-blocks')
            report = identification.inspect_run(project)
        if args.confirm_design:
            for item in report['issues']:
                if item['kind'] == 'design':
                    identification.acknowledge_design(project, item['key'], item['token'], 'CLI --confirm-design')
            report = identification.inspect_run(project)
        if not report['ready']:
            raise ValueError('Identification needs attention:\n' + '\n'.join('- ' + i['message'] for i in report['issues']))
        # ---- preparation (same rules as the GUI) ----
        if args.dissolution:
            pass
            if args.sample_type == 'Liquid':
                raise ValueError('--dissolution gives the masses of solid samples; it cannot be used with --sample-type Liquid.')
            info = dissolution_files.read_dissolution_file(args.dissolution, decimal=args.decimal)
            match = dissolution_files.match_dissolution(info, project)
            if not match['by_sequence'] or match['unmatched_samples'] or info['problems']:
                raise ValueError('Dissolution file not used (nothing applied): ' + dissolution_files.describe(info, match))
            project.extra_fields[dissolution_files.DISSOLUTION_KEY] = info
            args.sample_type = args.sample_type or 'Solid'
        if args.dissolution or args.sample_info or args.sample_type or args.dry_basis or args.accept_dilution_suggestions \
                or args.confirm_preparation:
            rows = preparation.rows_from_project(project)
            source = 'CLI'
            if args.dissolution:
                for r in rows:
                    e = match['by_sequence'][r.sequence]
                    r.mass_g = e['mass_g']
                    r.volume_ml = e.get('volume_ml', info.get('volume_ml'))
                    if e.get('dilution') is not None:
                        r.dilution = e['dilution']
                    if e.get('moisture_pct') is not None:
                        r.moisture_pct = e['moisture_pct']
                source = f'CLI dissolution file {Path(args.dissolution).name}'
            if args.sample_info:
                # start from the rows above, so the masses of a dissolution file are kept (F7)
                rows, problems = preparation.parse_preparation_table(args.sample_info, project, decimal=args.decimal, base=rows)
                if problems:
                    raise ValueError('Preparation table problems (nothing applied):\n' + '\n'.join(problems))
                source = f'CLI preparation table {Path(args.sample_info).name}'
            if args.accept_dilution_suggestions:
                sugg = preparation.pending_suggestions(project)
                for r in rows:
                    if r.sequence in sugg:
                        r.dilution = sugg[r.sequence]
            if args.dissolution or args.sample_info or args.confirm_preparation or args.accept_dilution_suggestions:
                preparation.apply_preparation(project, args.sample_type or st.sample_type, rows, source=source,
                                  reporting_basis='dry' if args.dry_basis else st.reporting_basis,
                                  sample_type_source='CLI --sample-type' if args.sample_type else None)
            elif args.sample_type or args.dry_basis:
                st.sample_type = args.sample_type or st.sample_type
                st.sample_type_source = 'CLI --sample-type' if args.sample_type else st.sample_type_source
                if args.dry_basis:
                    st.reporting_basis = 'dry'
        prep = preparation.preparation_status(project)
        if not prep['ready']:
            raise ValueError('Sample preparation is not confirmed (nothing exported):\n'
                             + '\n'.join('- ' + i['message'] for i in prep['items'])
                             + '\nUse --sample-type, --dissolution, --sample-info, --accept-dilution-suggestions and/or '
                             '--confirm-preparation.')
        for spec in args.regime:
            try:
                seq, element, choice = spec.split(':', 2)
                seq = int(seq)
            except ValueError:
                raise ValueError(f'--regime {spec!r}: use SEQ:ELEMENT:low|high') from None
            if choice not in ('low', 'high') or seq not in project.assignments:
                raise ValueError(f'--regime {spec!r}: unknown sequence or choice.')
            project.assignments[seq].standard_overrides[element] = choice
            pass
            project.decision_log.append({'action': 'standard_regime_decision', 'time': core.utc_now(), 'sequence': seq,
                                         'element': element, 'choice': choice, 'reason': 'CLI --regime'})
        for spec in args.exclude_replicates:
            parts = spec.split(':')
            try:
                seq, channel, numbers, reason = int(parts[0]), parts[1], parts[2], ':'.join(parts[3:])
                numbers = [int(x) for x in numbers.split(',') if x.strip()]
            except (ValueError, IndexError):
                raise ValueError(f'--exclude-replicates {spec!r}: use SEQ:CHANNEL:N[,N]:REASON') from None
            if seq not in project.assignments or channel not in project.channels:
                raise ValueError(f'--exclude-replicates {spec!r}: unknown sequence or channel.')
            core.exclude_replicates(project, seq, channel, numbers, reason)
        result = identification.analyze_identified(project)
        pathsout = workbooks.export_analysis(project, result, args.output, extra_files=args.extra_files)
        wrong = calibration.wrong_standards(project) if st.correction_model == 'instrument' else []
        if wrong:
            print(wording.alarm_text(wrong), file=sys.stderr)
        print(json.dumps({'result_rows': len(result.results),
                          'statuses': dict(Counter(r.status for r in result.results)),
                          'categories': dict(Counter(r.category for r in result.results)),
                          'method': project.settings.method, 'files': pathsout, 'notes': result.notes}, indent=2))
        return 2 if any('BLOCKED' in r.flags for r in result.results) else 0
