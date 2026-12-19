"""Version semantics: package, API, model, MCP protocol/server and schema versions."""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _support import ROOT, subprocess_env
import vip
from vip import API_VERSION, MCP_PROTOCOL_VERSIONS, MODEL_VERSION, PACKAGE_VERSION


class VersionSemanticsTests(unittest.TestCase):
    def test_version_constants_and_pyproject(self):
        self.assertEqual(vip.__version__, PACKAGE_VERSION)
        self.assertEqual(API_VERSION, '3.0.0')
        self.assertEqual(MODEL_VERSION, '2.1.0')
        self.assertIn('2025-11-25', MCP_PROTOCOL_VERSIONS)
        text = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')
        m = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), PACKAGE_VERSION)
        self.assertNotEqual(PACKAGE_VERSION, API_VERSION)

    def test_doctor_reports_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = subprocess_env(HOME=tmp); env.pop('VIP_DB', None); env.pop('VIP_CONFIG', None)
            r = subprocess.run([sys.executable, '-m', 'vip', 'doctor'], cwd=str(ROOT), text=True, capture_output=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            d = json.loads(r.stdout)
            self.assertEqual(d['version'], API_VERSION)
            self.assertEqual(d['package_version'], PACKAGE_VERSION)
            self.assertEqual(d['model_version'], MODEL_VERSION)

    def test_mcp_reports_protocol_and_package_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            req = [
                {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}},
                {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'initialize', 'params': {'protocolVersion': '2099-01-01'}},
            ]
            r = subprocess.run([sys.executable, '-m', 'vip.mcp_server'], cwd=str(ROOT), input='\n'.join(json.dumps(x) for x in req) + '\n',
                               text=True, capture_output=True, env=subprocess_env(VIP_DB=str(Path(tmp) / 'mcp.sqlite')), timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
            self.assertEqual(lines[0]['result']['protocolVersion'], '2025-11-25')
            self.assertEqual(lines[0]['result']['serverInfo']['version'], PACKAGE_VERSION)
            self.assertIn(lines[0]['result']['protocolVersion'], MCP_PROTOCOL_VERSIONS)
            self.assertEqual(lines[1]['error']['code'], -32600)  # already initialized

    def test_run_output_api_version_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = subprocess.run([sys.executable, '-m', 'vip', 'run', str(ROOT / 'examples' / 'v3_case.json'),
                                '--db', str(Path(tmp) / 'run.sqlite')], cwd=str(ROOT), text=True, capture_output=True, env=subprocess_env())
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)['version'], API_VERSION)


if __name__ == '__main__':
    unittest.main()
