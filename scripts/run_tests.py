"""Repeatable offline test entry for Value Investing Pro.

Runs the deterministic offline unit-test suite only; no live provider calls
are made. Live provider checks are separate (`vip doctor --online`) so network
failures cannot distort offline results.

The optional PDF test executes when pypdf is importable and is explicitly
reported as skipped when it is not installed.
"""
import argparse
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description='Run the deterministic offline VIP test suite.')
    parser.add_argument('-q', '--quiet', action='store_true', help='do not pass -v to unittest')
    args = parser.parse_args(argv)
    pypdf_available = importlib.util.find_spec('pypdf') is not None
    print(f'python={sys.version.split()[0]} pypdf_available={pypdf_available} mode=offline', flush=True)
    cmd = [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests']
    if not args.quiet:
        cmd.append('-v')
    env = dict(os.environ)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    completed = subprocess.run(cmd, cwd=str(ROOT), env=env)
    return completed.returncode


if __name__ == '__main__':
    sys.exit(main())
