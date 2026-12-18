"""python -m plasmatti"""
import sys

from .app import main

if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:                       # a short message, not a traceback
        print('Plasmatti error: ' + str(exc), file=sys.stderr)
        sys.exit(1)
