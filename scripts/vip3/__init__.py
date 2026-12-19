"""V3 research package.

Imports flat sibling modules (engine, validate, analytics) from the scripts
directory; make that directory importable even when vip3 is loaded as part of
the scripts package rather than as a top-level module.
"""
import sys
from pathlib import Path

_scripts = str(Path(__file__).resolve().parents[1])
if _scripts not in sys.path:
    sys.path.insert(0, _scripts)
