"""Configuration precedence, compatibility and CLI wiring tests."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _support import ROOT, subprocess_env
from vip.config import (DEFAULT_LOG_LEVEL, default_db, default_config_path, resolve_config,
                        resolve_tushare_token)


class ConfigUnitTests(unittest.TestCase):
    def test_defaults_use_compatible_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {'HOME': tmp}, clear=False):
                self.assertEqual(default_db(), str(Path(tmp) / '.value-investing-pro' / 'research.sqlite3'))
                self.assertEqual(default_config_path(), Path(tmp) / '.value-investing-pro' / 'config.json')
                cfg = resolve_config(env={})
                self.assertEqual(cfg.db_path, default_db())
                self.assertEqual(cfg.log_level, DEFAULT_LOG_LEVEL)
                self.assertFalse(cfg.config_file_loaded)

    def test_precedence_cli_env_file_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / 'config.json'
            cfg_path.write_text(json.dumps({'db_path': 'file.sqlite', 'log_level': 'warning'}), encoding='utf-8')
            env = {'VIP_CONFIG': str(cfg_path), 'VIP_DB': '/tmp/env.sqlite', 'VIP_LOG_LEVEL': 'ERROR'}
            from_file = resolve_config(env={'VIP_CONFIG': str(cfg_path)})
            self.assertEqual(from_file.db_path, str(Path(tmp) / 'file.sqlite'))
            self.assertEqual(from_file.log_level, 'WARNING')
            self.assertTrue(from_file.config_file_loaded)
            from_env = resolve_config(env=env)
            self.assertEqual(from_env.db_path, '/tmp/env.sqlite')
            self.assertEqual(from_env.log_level, 'ERROR')
            from_cli = resolve_config(db='/tmp/cli.sqlite', log_level='DEBUG', env=env)
            self.assertEqual(from_cli.db_path, '/tmp/cli.sqlite')
            self.assertEqual(from_cli.log_level, 'DEBUG')

    def test_explicit_config_path_product_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg1 = Path(tmp) / 'one.json'; cfg2 = Path(tmp) / 'two.json'
            cfg1.write_text(json.dumps({'db_path': '/tmp/one.sqlite'}), encoding='utf-8')
            cfg2.write_text(json.dumps({'db_path': '/tmp/two.sqlite'}), encoding='utf-8')
            cfg = resolve_config(config_path=str(cfg2), env={'VIP_CONFIG': str(cfg1)})
            self.assertEqual(cfg.db_path, '/tmp/two.sqlite')
            self.assertEqual(cfg.config_path, str(cfg2))

    def test_config_file_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / 'config.json'
            cfg.write_text(json.dumps({'db_path': '/tmp/x.sqlite', 'tushare_token': 'nope'}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'unsupported keys'):
                resolve_config(env={'VIP_CONFIG': str(cfg)})
            cfg.write_text('{not json', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'invalid JSON'):
                resolve_config(env={'VIP_CONFIG': str(cfg)})
            with self.assertRaisesRegex(ValueError, 'config file not found'):
                resolve_config(env={'VIP_CONFIG': str(Path(tmp) / 'missing.json')})
            with self.assertRaisesRegex(ValueError, 'config file not found'):
                resolve_config(config_path=str(Path(tmp) / 'missing-explicit.json'), env={})
            cfg.write_text(json.dumps({'log_level': 'LOUD'}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'log level'):
                resolve_config(env={'VIP_CONFIG': str(cfg)})
            with self.assertRaisesRegex(ValueError, 'log level'):
                resolve_config(env={'VIP_LOG_LEVEL': 'NOPE'})

    def test_tushare_token_environment_only(self):
        self.assertEqual(resolve_tushare_token({'TUSHARE_TOKEN': 'secret'}), 'secret')
        self.assertIsNone(resolve_tushare_token({}))
        self.assertIsNone(resolve_tushare_token({'TUSHARE_TOKEN': ''}))


class ConfigCLITests(unittest.TestCase):
    def _import_local(self, args, env):
        return subprocess.run([sys.executable, '-m', 'vip', *args, 'import-local-facts', '000333.SZ',
                               str(ROOT / 'examples' / 'explicit_facts.csv')],
                              cwd=str(ROOT), text=True, capture_output=True, env=env)

    def test_cli_priority_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cfg = t / 'config.json'
            file_db = t / 'file.sqlite'; env_db = t / 'env.sqlite'; cli_db = t / 'cli.sqlite'
            cfg.write_text(json.dumps({'db_path': str(file_db)}), encoding='utf-8')
            base = subprocess_env(VIP_CONFIG=str(cfg), VIP_DB=str(env_db))
            base.pop('TUSHARE_TOKEN', None)

            r = self._import_local(['--db', str(cli_db)], base)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('raw_id', json.loads(r.stdout))
            self.assertTrue(cli_db.is_file()); self.assertFalse(env_db.exists()); self.assertFalse(file_db.exists())

            r = self._import_local([], base)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(env_db.is_file()); self.assertFalse(file_db.exists())

            file_only = dict(base); file_only.pop('VIP_DB')
            r = self._import_local([], file_only)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(file_db.is_file())

    def test_legacy_wrapper_honours_config_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp); cli_db = t / 'legacy-cli.sqlite'; env_db = t / 'legacy-env.sqlite'
            env = subprocess_env(VIP_DB=str(env_db))
            r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'vip.py'), '--db', str(cli_db),
                                'import-local-facts', '000333.SZ', str(ROOT / 'examples' / 'explicit_facts.csv')],
                               cwd=str(ROOT), text=True, capture_output=True, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(cli_db.is_file()); self.assertFalse(env_db.exists())


if __name__ == '__main__':
    unittest.main()
