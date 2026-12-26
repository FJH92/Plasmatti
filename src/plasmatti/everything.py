"""Every name of every module in one namespace (used by the tests and by scripts).

    import plasmatti.everything as P
    project = P.load_demo(prepared=True)
    analysis = P.analyze_identified(project)
"""
import importlib as _importlib

from . import resources as _resources

_MODULES = ['resources', 'tables', 'recognition', 'core', 'wording', 'nrbf', 'icp_expert', 'vendor_exports', 'methods', 'winlab_db', 'spectra', 'importers', 'preparation', 'dissolution_files', 'identification', 'history', 'workbooks', 'explanations', 'word_report', 'build', 'cli', 'gui.widgets', 'gui.wizard', 'app']
for _name in _MODULES:
    if _name.startswith('gui.') and not _resources.HAVE_QT:
        continue
    _module = _importlib.import_module('.' + _name, __package__)
    globals().update({k: v for k, v in vars(_module).items() if not k.startswith('__')})
