"""Skill helper scripts package.

The flat helper modules (engine, validate, analytics, audit) are imported by
name from vip3 and by tests that put this directory on sys.path. Insert this
directory into sys.path when the package is imported so callers can also use
``import scripts.vip3.pipeline`` without manual path setup.
"""
import sys
from pathlib import Path

_here = str(Path(__file__).resolve().parent)
if _here not in sys.path:
    sys.path.insert(0, _here)
