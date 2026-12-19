"""Shared test bootstrap: make src/vip importable without installing the package."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def subprocess_env(**extra):
    """Environment for subprocess entry-point tests (keeps any existing PYTHONPATH)."""
    env = dict(os.environ)
    paths = [str(SRC)]
    if env.get('PYTHONPATH'):
        paths.append(env['PYTHONPATH'])
    env['PYTHONPATH'] = os.pathsep.join(paths)
    env.update({k: str(v) for k, v in extra.items()})
    return env
