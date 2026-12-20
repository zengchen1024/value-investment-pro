"""Doctor isolation, exit-code and optional-provider tests."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _support import ROOT, subprocess_env
from vip import cli, doctor


class DoctorTests(unittest.TestCase):
    def test_offline_never_creates_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            env = subprocess_env(HOME=str(t / 'home'))
            env.pop('VIP_DB', None); env.pop('VIP_CONFIG', None); env.pop('TUSHARE_TOKEN', None)
            formal = t / 'formal' / 'research.sqlite3'
            r = subprocess.run([sys.executable, '-m', 'vip', '--db', str(formal), 'doctor'],
                               cwd=str(ROOT), text=True, capture_output=True, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            payload = json.loads(r.stdout)
            self.assertEqual(payload['online'], 'NOT_TESTED')
            self.assertEqual(payload['optional']['tushare']['status'], 'UNVERIFIED')
            self.assertEqual(payload['database'], 'not_opened')
            self.assertFalse(formal.exists())
            self.assertFalse((t / 'formal').exists())
            self.assertFalse((t / 'home' / '.value-investing-pro').exists())

    def test_online_uses_temporary_database_and_reports_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            formal = Path(tmp) / 'formal.sqlite'

            def ok_probe(db, name, args):
                return {'tool': name, 'symbol': args.get('symbol')}

            with patch.dict('os.environ', {'VIP_DB': str(formal)}, clear=False), \
                 patch('vip.doctor.invoke', side_effect=ok_probe):
                payload, code = doctor.run_doctor(online=True)
            self.assertEqual(code, 0)
            self.assertEqual(payload['database'], 'temporary (removed)')
            self.assertEqual({k: v['status'] for k, v in payload['online'].items()},
                             {'cninfo': 'PASS', 'eastmoney_price': 'PASS', 'eastmoney_income': 'PASS'})
            self.assertFalse(formal.exists())

            def failing_probe(db, name, args):
                if name == 'get_stock_price':
                    raise ValueError('Remote end closed connection without response')
                return {'tool': name}

            with patch('vip.doctor.invoke', side_effect=failing_probe):
                payload, code = doctor.run_doctor(online=True)
            self.assertEqual(code, 1)
            self.assertEqual(payload['online']['eastmoney_price']['status'], 'FAIL')
            self.assertIn('Remote end closed connection', payload['online']['eastmoney_price']['error'])
            self.assertEqual(payload['online']['cninfo']['status'], 'PASS')

    def test_price_fallback_marks_required_endpoint_failed(self):
        def probe(db, name, args):
            if name == 'get_stock_price':
                return {'snapshots': [], 'fallback_used': True, 'primary_source': 'eastmoney',
                        'fallback_errors': [{'eastmoney_error': 'Remote end closed connection without response'}], 'sources': ['tencent']}
            return {'tool': name}

        with patch('vip.doctor.invoke', side_effect=probe):
            payload, code = doctor.run_doctor(online=True)
        self.assertEqual(code, 1)
        self.assertEqual(payload['online']['eastmoney_price']['status'], 'FAIL')
        self.assertIn('fallback used', payload['online']['eastmoney_price']['error'])
        self.assertEqual(payload['online']['cninfo']['status'], 'PASS')

    def test_cli_exit_code_and_optional_unverified(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict('os.environ', {'TUSHARE_TOKEN': 'super-secret-token-should-not-leak'}, clear=False):
                out = io.StringIO()
                with patch('vip.doctor.invoke', return_value={'ok': True}):
                    with contextlib.redirect_stdout(out):
                        code = cli.main(['doctor', '--online'])
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload['optional']['tushare']['status'], 'NOT_CHECKED')
            self.assertNotIn('super-secret-token-should-not-leak', out.getvalue())
            self.assertFalse((Path(tmp) / '.value-investing-pro').exists())

            out = io.StringIO()
            with patch('vip.doctor.invoke', side_effect=ValueError('provider down')):
                with contextlib.redirect_stdout(out):
                    code = cli.main(['doctor', '--online'])
            self.assertEqual(code, 1)
            self.assertTrue(all(v['status'] == 'FAIL' for v in json.loads(out.getvalue())['online'].values()))

    def test_secret_never_printed_in_subprocess(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = subprocess_env(HOME=tmp, TUSHARE_TOKEN='very-secret-token-value')
            env.pop('VIP_DB', None); env.pop('VIP_CONFIG', None)
            r = subprocess.run([sys.executable, '-m', 'vip', 'doctor'], cwd=str(ROOT), text=True,
                               capture_output=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn('very-secret-token-value', r.stdout + r.stderr)
            self.assertEqual(json.loads(r.stdout)['optional']['tushare']['status'], 'NOT_CHECKED')


if __name__ == '__main__':
    unittest.main()
