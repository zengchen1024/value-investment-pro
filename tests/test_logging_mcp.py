"""Logging-to-stderr and MCP stdout-protocol hygiene tests."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _support import ROOT, subprocess_env


class LoggingTests(unittest.TestCase):
    def test_cli_debug_logs_go_to_stderr_only(self):
        env = subprocess_env()
        r = subprocess.run([sys.executable, '-m', 'vip', '--log-level', 'DEBUG', 'tools'],
                           cwd=str(ROOT), text=True, capture_output=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(json.loads(r.stdout)), 42)
        self.assertIn('command=tools', r.stderr)
        self.assertNotIn('command=tools', r.stdout)

    def test_mcp_debug_logs_never_pollute_stdout(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = subprocess_env(VIP_DB=str(Path(tmp) / 'mcp.sqlite'), VIP_LOG_LEVEL='DEBUG')
            req = [
                {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}},
                {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
            ]
            r = subprocess.run([sys.executable, '-m', 'vip.mcp_server'], cwd=str(ROOT), text=True,
                               capture_output=True, env=env, input='\n'.join(json.dumps(x) for x in req) + '\n',
                               timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = [x for x in r.stdout.splitlines() if x.strip()]
            self.assertEqual(len(lines), 2)
            parsed = [json.loads(x) for x in lines]
            self.assertEqual(parsed[0]['id'], 1)
            self.assertEqual(len(parsed[1]['result']['tools']), 42)
            self.assertIn('starting MCP stdio server', r.stderr)

    def test_mcp_explicit_db_argument(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'explicit.sqlite'
            env = subprocess_env()
            env.pop('VIP_DB', None); env.pop('VIP_CONFIG', None)
            req = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}}]
            r = subprocess.run([sys.executable, '-m', 'vip.mcp_server', '--db', str(db), '--log-level', 'ERROR'],
                               cwd=str(ROOT), text=True, capture_output=True, env=env,
                               input='\n'.join(json.dumps(x) for x in req) + '\n', timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout.strip())['result']['protocolVersion'], '2025-11-25')
            self.assertTrue(db.is_file())


if __name__ == '__main__':
    unittest.main()
