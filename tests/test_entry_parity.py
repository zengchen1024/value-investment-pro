"""CLI / legacy wrapper / MCP parity and cwd-independence tests."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _support import ROOT, subprocess_env


def _run(args, cwd, env):
    return subprocess.run([sys.executable, *args], cwd=cwd, text=True, capture_output=True, env=env)


def _mcp_call(db_path, tool, arguments):
    req = [
        {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}},
        {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': tool, 'arguments': arguments}},
    ]
    env = subprocess_env(VIP_DB=str(db_path))
    return subprocess.run([sys.executable, 'scripts/mcp_server.py'], cwd=str(ROOT), text=True,
                          capture_output=True, env=env, input='\n'.join(json.dumps(x) for x in req) + '\n', timeout=15)


class EntryParityTests(unittest.TestCase):
    def test_new_and_legacy_cli_tools_equal(self):
        env = subprocess_env()
        new = _run(['-m', 'vip', 'tools'], ROOT, env)
        old = _run([str(ROOT / 'scripts' / 'vip.py'), 'tools'], ROOT, env)
        self.assertEqual(new.returncode, 0, new.stderr)
        self.assertEqual(old.returncode, 0, old.stderr)
        self.assertEqual(json.loads(new.stdout), json.loads(old.stdout))

    def test_new_legacy_mcp_same_tool_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            args = {'weight': 0.4, 'declines': [0.7]}
            args_file = t / 'args.json'; args_file.write_text(json.dumps(args), encoding='utf-8')
            env = subprocess_env()
            new = _run(['-m', 'vip', '--db', str(t / 'new.sqlite'), 'call', 'run_portfolio_stress', str(args_file)], ROOT, env)
            old = _run([str(ROOT / 'scripts' / 'vip.py'), '--db', str(t / 'old.sqlite'), 'call',
                        'run_portfolio_stress', str(args_file)], ROOT, env)
            self.assertEqual(new.returncode, 0, new.stdout + new.stderr)
            self.assertEqual(old.returncode, 0, old.stdout + old.stderr)
            new_result = json.loads(new.stdout); old_result = json.loads(old.stdout)
            mcp = _mcp_call(t / 'mcp.sqlite', 'run_portfolio_stress', args)
            self.assertEqual(mcp.returncode, 0, mcp.stderr)
            lines = [json.loads(x) for x in mcp.stdout.splitlines() if x.strip()]
            mcp_result = json.loads(lines[1]['result']['content'][0]['text'])
            self.assertEqual(new_result, old_result)
            self.assertEqual(new_result, mcp_result)
            self.assertAlmostEqual(new_result[0]['direct_portfolio_loss'], .28)

    def test_new_and_legacy_run_same_business_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp); env = subprocess_env()
            new = _run(['-m', 'vip', 'run', str(ROOT / 'examples' / 'v3_case.json'), '--db', str(t / 'new.sqlite')], ROOT, env)
            old = _run([str(ROOT / 'scripts' / 'run.py'), str(ROOT / 'examples' / 'v3_case.json'), '--db', str(t / 'old.sqlite')], ROOT, env)
            self.assertEqual(new.returncode, 0, new.stdout + new.stderr)
            self.assertEqual(old.returncode, 0, old.stdout + old.stderr)
            self.assertEqual(json.loads(new.stdout), json.loads(old.stdout))
            self.assertEqual(json.loads(new.stdout)['decision']['action'], 'DEFER')

    def test_module_entry_works_from_arbitrary_cwd(self):
        with tempfile.TemporaryDirectory(prefix='weird-name-') as tmp:
            env = subprocess_env()
            r = _run(['-m', 'vip', 'tools'], tmp, env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(len(json.loads(r.stdout)), 29)
            r = _run(['-m', 'vip', 'doctor'], tmp, env | {'HOME': tmp})
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_legacy_runner_wrapper(self):
        env = subprocess_env()
        r = _run([str(ROOT / 'scripts' / 'legacy_run.py'), str(ROOT / 'examples' / 'synthetic_case.json')], ROOT, env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out['decision']['action'], 'DEFER')
        self.assertEqual(out['version'], '2.1.0')

    def test_repeatable_offline_test_entry(self):
        self.assertTrue((ROOT / 'scripts' / 'run_tests.py').is_file())
        r = _run([str(ROOT / 'scripts' / 'run_tests.py'), '--help'], ROOT, subprocess_env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('offline', r.stdout)

    def test_legacy_wrappers_exist(self):
        for name in ('vip.py', 'run.py', 'build_case.py', 'mcp_server.py', 'demo_v3.py', 'legacy_run.py'):
            self.assertTrue((ROOT / 'scripts' / name).is_file(), name)
        # Compatibility wrappers must not contain old business implementations.
        for f in (ROOT / 'scripts').glob('*.py'):
            text = f.read_text(encoding='utf-8')
            self.assertNotIn('def forecast(', text, f.name)
            self.assertNotIn('def evaluate(', text, f.name)


if __name__ == '__main__':
    unittest.main()
