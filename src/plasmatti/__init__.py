"""Plasmatti: open-source post-processing of ICP-OES results.

    python -m plasmatti                     the desktop application
    python -m plasmatti analyze --help      the command line (also: history, methods)
    python -m plasmatti --check-demo        headless check of the demo session

The calculation modules (core, importers, identification, workbooks and others) need no PySide6 and can be used
as a library; plasmatti.gui needs PySide6."""

__version__ = '1.0.0'          # the same as core.APP_VERSION
