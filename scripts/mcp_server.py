"""Compatibility wrapper for the local stdio MCP server; prefer `vip-mcp`.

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
    raise SystemExit(_dispatch('vip.mcp_server', sys.argv[1:]))
