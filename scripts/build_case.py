"""Compatibility wrapper for case scaffold building; preserves legacy build_case.py behavior (no --db means offline build).

Dispatches to the installed ``vip`` package with ``python -m`` so the
repository's ``scripts/vip.py`` filename cannot shadow the ``vip`` package.
Install the package with ``python -m pip install -e .`` first.
"""
import os
import subprocess
import sys


def _dispatch(module, args):
    cmd = [sys.executable, '-m', module, *args]
    if os.name == 'posix':
        os.execv(sys.executable, cmd)
    return subprocess.call(cmd)


if __name__ == '__main__':
    raise SystemExit(_dispatch('vip.build_case', sys.argv[1:]))
