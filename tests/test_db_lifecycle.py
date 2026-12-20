"""Database lifecycle: schema classification, migrations, backup/restore and integrity checks."""
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _support import ROOT, subprocess_env
from vip import database
from vip import schema as vip_schema
from vip import API_VERSION, MODEL_VERSION, PACKAGE_VERSION
from vip.database import DatabaseLifecycleError, Migration, SchemaRefusedError
from vip.schema import CURRENT_SCHEMA_VERSION
from vip.v3 import pipeline, providers
from vip.v3.store import Store, canonical, sha
from test_v3 import C, P, S, case, pc, raw


def populate(path, with_review=False):
    """Create a populated current-schema database using existing V3 fixtures."""
    with Store(path) as db:
        for kind in providers.MAP:
            providers.ingest(db, S, kind, 'https://datacenter-web.eastmoney.com/api/data/v1/get', raw(kind), 'fixture')
        providers.ingest(db, S, 'price', 'https://push2his.eastmoney.com/api/qt/stock/kline/get', pc(), 'fixture')
        raw_id = db.db.execute('SELECT id FROM raw LIMIT 1').fetchone()[0]
        with db.db:
            db.db.execute('INSERT OR IGNORE INTO filings VALUES(?,?,?,?,?,?)',
                          ('filing-fixture-1', raw_id, S, '2026-03-10', 'fixture filing',
                           'https://static.cninfo.com.cn/fixture.pdf'))
        result = pipeline.evaluate(db, case())
        if with_review:
            c = case()
            bundle = pipeline.materialize(db, c)
            review = {
                'case_sha256': sha(canonical(c)), 'bundle_sha256': bundle['digest'],
                'reviewer': 'test-reviewer', 'source_findings': 'fixture source findings',
                'economic_findings': 'fixture economic findings', 'source_status': 'UNKNOWN',
                'economic_status': 'UNKNOWN',
                'judgments': {k: {'status': 'UNKNOWN'} for k in ('quality', 'fatal_risk_absent')},
            }
            pipeline.register_review(db, c, review)
        return result['run_id']


def dump_rows(path):
    conn = sqlite3.connect(path)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        out = {}
        for table in tables:
            rows = conn.execute(f'SELECT * FROM "{table}"').fetchall()
            out[table] = sorted(rows, key=repr)
        return out
    finally:
        conn.close()


def make_legacy(src, dst, drop_reviews=False, drop_index=False):
    shutil.copyfile(src, dst)
    conn = sqlite3.connect(dst)
    try:
        conn.execute('PRAGMA foreign_keys = OFF')
        conn.execute('PRAGMA user_version = 0')
        if drop_reviews:
            conn.execute('DROP TABLE IF EXISTS reviews')
        if drop_index:
            conn.execute('DROP INDEX IF EXISTS fact_lookup')
        for table in ('workflow_stages', 'workflows', 'artifacts',
                      'run_snapshots', 'snapshot_facts', 'snapshots', 'raw_observations'):
            conn.execute(f'DROP TABLE IF EXISTS {table}')
        conn.commit()
    finally:
        conn.close()


def make_v1(src, dst, drop_reviews=False, drop_index=False):
    shutil.copyfile(src, dst)
    conn = sqlite3.connect(dst)
    try:
        conn.execute('PRAGMA foreign_keys = OFF')
        conn.execute('PRAGMA user_version = 1')
        if drop_reviews:
            conn.execute('DROP TABLE IF EXISTS reviews')
        if drop_index:
            conn.execute('DROP INDEX IF EXISTS fact_lookup')
        for table in ('workflow_stages', 'workflows', 'artifacts',
                      'run_snapshots', 'snapshot_facts', 'snapshots', 'raw_observations'):
            conn.execute(f'DROP TABLE IF EXISTS {table}')
        conn.commit()
    finally:
        conn.close()


class SchemaClassificationTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.root = Path(self.t.name)

    def tearDown(self):
        self.t.cleanup()

    def test_status_classifies_missing_blank_legacy_current_unknown_future(self):
        missing = self.root / 'missing.sqlite'
        st = database.status(missing)
        self.assertEqual((st['status'], st['state'], st['supported']), ('MISSING', 'missing', False))

        blank = self.root / 'blank.sqlite'; blank.touch()
        st = database.status(blank)
        self.assertEqual((st['status'], st['state'], st['supported'], st['migration_required']),
                         ('OK', 'blank', True, True))

        current = self.root / 'current.sqlite'; populate(current)
        st = database.status(current)
        self.assertEqual((st['status'], st['state'], st['user_version']), ('OK', 'current_v3', CURRENT_SCHEMA_VERSION))
        self.assertIn('fact_lookup', st['indexes'])

        legacy = self.root / 'legacy.sqlite'; make_legacy(current, legacy, drop_reviews=True)
        st = database.status(legacy)
        self.assertEqual((st['status'], st['state'], st['schema_version'], st['migration_required']),
                         ('OK', 'legacy_v0', 0, True))

        unknown = self.root / 'unknown.sqlite'
        conn = sqlite3.connect(unknown); conn.execute('CREATE TABLE mystery(x)'); conn.commit(); conn.close()
        st = database.status(unknown)
        self.assertEqual((st['status'], st['state'], st['supported']), ('UNSUPPORTED', 'unknown', False))

        future = self.root / 'future.sqlite'; shutil.copyfile(current, future)
        conn = sqlite3.connect(future); conn.execute('PRAGMA user_version = 99'); conn.commit(); conn.close()
        st = database.status(future)
        self.assertEqual((st['status'], st['state'], st['supported']), ('UNSUPPORTED', 'future', False))

        corrupt = self.root / 'corrupt.sqlite'; corrupt.write_bytes(b'not a sqlite database' * 10)
        st = database.status(corrupt)
        self.assertEqual(st['state'], 'unknown')
        self.assertFalse(st['supported'])

    def test_status_and_check_are_read_only(self):
        current = self.root / 'current.sqlite'; populate(current, with_review=True)
        legacy = self.root / 'legacy.sqlite'; make_legacy(current, legacy, drop_index=True)
        for path in (current, legacy):
            before = database.file_sha256(path)
            database.status(path)
            database.check(path)
            self.assertEqual(database.file_sha256(path), before, path.name)

    def test_store_schema_rules(self):
        current = self.root / 'current.sqlite'; populate(current)
        with Store(current) as db:
            self.assertEqual((db.schema_state, db.schema_version), ('current_v3', CURRENT_SCHEMA_VERSION))
            self.assertEqual(db.db.execute('PRAGMA user_version').fetchone()[0], CURRENT_SCHEMA_VERSION)

        legacy = self.root / 'legacy.sqlite'; make_legacy(current, legacy, drop_reviews=True)
        before = database.file_sha256(legacy)
        with Store(legacy) as db:
            self.assertEqual((db.schema_state, db.schema_version), ('legacy_v0', 0))
            self.assertGreater(len(db.facts(S, C)), 0)
        self.assertEqual(database.file_sha256(legacy), before)

        unknown = self.root / 'unknown.sqlite'
        conn = sqlite3.connect(unknown); conn.execute('CREATE TABLE mystery(x)'); conn.commit(); conn.close()
        before = database.file_sha256(unknown)
        with self.assertRaises(ValueError):
            Store(unknown)
        self.assertEqual(database.file_sha256(unknown), before)

        future = self.root / 'future.sqlite'; shutil.copyfile(current, future)
        conn = sqlite3.connect(future); conn.execute('PRAGMA user_version = 7'); conn.commit(); conn.close()
        before = database.file_sha256(future)
        with self.assertRaises(ValueError):
            Store(future)
        self.assertEqual(database.file_sha256(future), before)

    def test_check_detects_tampering_in_each_record_type(self):
        base = self.root / 'base.sqlite'; populate(base, with_review=True)
        result = database.check(base)
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual(result['hashes']['mismatch_count'], 0)
        self.assertGreater(result['hashes']['raw_checked'], 0)
        self.assertGreater(result['hashes']['facts_checked'], 0)
        self.assertGreater(result['hashes']['runs_checked'], 0)
        self.assertGreater(result['hashes']['reviews_checked'], 0)

        manipulations = {
            'raw': "UPDATE raw SET body = CAST(body AS BLOB) || X'00' WHERE rowid = (SELECT MIN(rowid) FROM raw)",
            'facts': "UPDATE facts SET value = value + 1 WHERE rowid = (SELECT MIN(rowid) FROM facts)",
            'runs': "UPDATE runs SET body = CAST(body AS BLOB) || X'20' WHERE rowid = (SELECT MIN(rowid) FROM runs)",
            'reviews': "UPDATE reviews SET body = CAST(body AS BLOB) || X'20' WHERE rowid = (SELECT MIN(rowid) FROM reviews)",
        }
        for name, sql in manipulations.items():
            p = self.root / ('tampered_' + name + '.sqlite')
            shutil.copyfile(base, p)
            conn = sqlite3.connect(p); conn.execute(sql); conn.commit(); conn.close()
            before = database.file_sha256(p)
            r = database.check(p)
            self.assertEqual(r['status'], 'FAIL', name)
            self.assertGreater(r['hashes']['mismatch_count'], 0, name)
            self.assertEqual(database.file_sha256(p), before)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.root = Path(self.t.name)

    def tearDown(self):
        self.t.cleanup()

    def test_migrate_legacy_preserves_records_and_is_idempotent(self):
        current = self.root / 'current.sqlite'; run_id = populate(current, with_review=True)
        legacy = self.root / 'legacy.sqlite'; make_legacy(current, legacy, drop_index=True)
        before_rows = dump_rows(legacy)
        before_hash = database.file_sha256(legacy)

        dry = database.migrate(legacy, dry_run=True)
        self.assertTrue(dry['dry_run']); self.assertTrue(dry['would_modify'])
        self.assertEqual([(m['from_version'], m['to_version']) for m in dry['migrations']], [(0, 1), (1, 2), (2, 3)])
        self.assertEqual(database.file_sha256(legacy), before_hash)
        self.assertEqual(database.status(legacy)['state'], 'legacy_v0')

        backup_out = self.root / 'pre.sqlite'
        result = database.migrate(legacy, backup_out=str(backup_out))
        self.assertEqual(result['status'], 'OK'); self.assertTrue(result['changed'])
        self.assertEqual(result['schema_version'], CURRENT_SCHEMA_VERSION)
        self.assertTrue(backup_out.is_file())
        self.assertTrue(Path(str(backup_out) + '.manifest.json').is_file())
        self.assertEqual(result['backup']['manifest']['schema_version'], 0)
        self.assertEqual(result['backup']['manifest']['schema_state'], 'legacy_v0')
        self.assertEqual(database.status(legacy)['state'], 'current_v3')
        self.assertEqual(database.check(legacy)['status'], 'PASS')
        after_old = {k: v for k, v in dump_rows(legacy).items() if k in before_rows}
        self.assertEqual(after_old, before_rows)
        conn = sqlite3.connect(legacy)
        try:
            obs = conn.execute('SELECT COUNT(*), COUNT(DISTINCT raw_id) FROM raw_observations').fetchone()
            raw_n = conn.execute('SELECT COUNT(*) FROM raw').fetchone()[0]
            self.assertEqual(obs, (raw_n, raw_n))
        finally:
            conn.close()
        with Store(legacy) as db:
            self.assertEqual(db.schema_state, 'current_v3')
            loaded = db.load_run(run_id)
            self.assertEqual(loaded['result']['decision']['action'], 'DEFER')

        after_first = database.file_sha256(legacy)
        again = database.migrate(legacy)
        self.assertFalse(again['changed'])
        self.assertEqual(again['migrations'], [])
        self.assertIsNone(again['backup'])
        self.assertEqual(database.file_sha256(legacy), after_first)

    def test_migrate_legacy_without_reviews_creates_v1_schema(self):
        current = self.root / 'current.sqlite'; populate(current)
        legacy = self.root / 'legacy.sqlite'; make_legacy(current, legacy, drop_reviews=True, drop_index=True)
        result = database.migrate(legacy, backup_out=str(self.root / 'backup.sqlite'))
        self.assertEqual(result['schema_version'], CURRENT_SCHEMA_VERSION)
        st = database.status(legacy)
        self.assertIn('reviews', st['tables']); self.assertIn('fact_lookup', st['indexes'])
        self.assertEqual(database.check(legacy)['status'], 'PASS')

    def test_migration_failure_rolls_back(self):
        current = self.root / 'current.sqlite'; populate(current)
        legacy = self.root / 'legacy.sqlite'; make_legacy(current, legacy, drop_reviews=True, drop_index=True)
        before_rows = dump_rows(legacy); before_hash = database.file_sha256(legacy)

        def failing(conn):
            conn.execute('CREATE TABLE partial_migration(x INTEGER)')
            raise RuntimeError('injected migration failure')

        bad = Migration(0, 1, 'failing_test_migration', failing)
        backup_out = self.root / 'pre.sqlite'
        with self.assertRaises(DatabaseLifecycleError) as ctx:
            database.migrate(legacy, backup_out=str(backup_out), migrations=(bad, database.MIGRATIONS[1], database.MIGRATIONS[2]))
        self.assertIn('rolled back', str(ctx.exception))
        self.assertTrue(backup_out.is_file())
        st = database.status(legacy)
        self.assertEqual((st['state'], st['user_version']), ('legacy_v0', 0))
        self.assertNotIn('partial_migration', st['tables'])
        self.assertNotIn('reviews', st['tables'])
        self.assertEqual(dump_rows(legacy), before_rows)
        self.assertEqual(database.file_sha256(legacy), before_hash)
        self.assertEqual(database.check(legacy)['status'], 'PASS')  # legacy data itself remains valid

    def test_migrate_blank_initializes_current_schema(self):
        blank = self.root / 'blank.sqlite'; blank.touch()
        dry = database.migrate(blank, dry_run=True)
        self.assertTrue(dry['would_modify'])
        self.assertEqual(blank.stat().st_size, 0)
        result = database.migrate(blank)
        self.assertTrue(result['changed'])
        self.assertEqual(database.status(blank)['state'], 'current_v3')
        self.assertEqual(database.check(blank)['status'], 'PASS')

    def test_migrate_refuses_unknown_and_future_without_modifying(self):
        unknown = self.root / 'unknown.sqlite'
        conn = sqlite3.connect(unknown); conn.execute('CREATE TABLE mystery(x)'); conn.commit(); conn.close()
        before = database.file_sha256(unknown)
        for dry in (True, False):
            with self.assertRaises(SchemaRefusedError):
                database.migrate(unknown, dry_run=dry)
            self.assertEqual(database.file_sha256(unknown), before)

        current = self.root / 'current.sqlite'; populate(current)
        future = self.root / 'future.sqlite'; shutil.copyfile(current, future)
        conn = sqlite3.connect(future); conn.execute('PRAGMA user_version = 50'); conn.commit(); conn.close()
        before = database.file_sha256(future)
        for dry in (True, False):
            with self.assertRaises(SchemaRefusedError) as ctx:
                database.migrate(future, dry_run=dry)
            self.assertEqual(ctx.exception.state, 'future')
            self.assertEqual(database.file_sha256(future), before)

    def test_migrate_missing_database_errors(self):
        with self.assertRaises(DatabaseLifecycleError):
            database.migrate(self.root / 'missing.sqlite')


class BackupRestoreTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.root = Path(self.t.name)
        self.db = self.root / 'research.sqlite'
        self.run_id = populate(self.db, with_review=True)

    def tearDown(self):
        self.t.cleanup()

    def test_backup_manifest_and_restore_roundtrip(self):
        before = database.file_sha256(self.db)
        out = self.root / 'backup.sqlite'
        result = database.backup(self.db, out)
        manifest_path = Path(str(out) + '.manifest.json')
        self.assertEqual(result['status'], 'OK')
        self.assertTrue(out.is_file()); self.assertTrue(manifest_path.is_file())
        self.assertEqual(database.file_sha256(self.db), before)
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        self.assertEqual(manifest['schema_version'], CURRENT_SCHEMA_VERSION)
        self.assertEqual(manifest['package_version'], PACKAGE_VERSION)
        self.assertEqual(manifest['api_version'], API_VERSION)
        self.assertEqual(manifest['model_version'], MODEL_VERSION)
        self.assertEqual(manifest['size_bytes'], out.stat().st_size)
        self.assertEqual(manifest['sha256'], database.file_sha256(out))
        self.assertEqual(manifest['integrity_check'], 'ok')
        self.assertTrue(manifest['created_at'])
        self.assertEqual(manifest['table_counts'], database.check(self.db)['table_counts'])

        restored = self.root / 'restored.sqlite'
        rr = database.restore(out, restored)
        self.assertEqual(rr['status'], 'OK')
        self.assertEqual(database.file_sha256(restored), manifest['sha256'])
        self.assertEqual(database.check(restored)['status'], 'PASS')
        self.assertEqual(dump_rows(restored), dump_rows(self.db))
        with Store(restored) as store:
            self.assertEqual(store.load_run(self.run_id)['result']['decision']['action'], 'DEFER')

    def test_backup_refuses_overwrite_and_missing_source(self):
        with self.assertRaises(DatabaseLifecycleError):
            database.backup(self.root / 'missing.sqlite', self.root / 'x.sqlite')
        out = self.root / 'backup.sqlite'
        database.backup(self.db, out)
        before = database.file_sha256(out)
        with self.assertRaises(DatabaseLifecycleError):
            database.backup(self.db, out)
        self.assertEqual(database.file_sha256(out), before)

    def test_restore_refuses_overwrite_and_validates_checksum_manifest_schema(self):
        out = self.root / 'backup.sqlite'; database.backup(self.db, out)
        existing = self.root / 'existing.sqlite'; existing.write_text('do not overwrite', encoding='utf-8')
        before = existing.read_bytes()
        with self.assertRaises(DatabaseLifecycleError):
            database.restore(out, existing)
        self.assertEqual(existing.read_bytes(), before)

        tampered = self.root / 'tampered.sqlite'; shutil.copyfile(out, tampered)
        shutil.copyfile(str(out) + '.manifest.json', str(tampered) + '.manifest.json')
        with tampered.open('r+b') as f:
            f.seek(0, 2); f.write(b'X')
        destination = self.root / 'restore_fail.sqlite'
        with self.assertRaises(DatabaseLifecycleError):
            database.restore(tampered, destination)
        self.assertFalse(destination.exists())

        bad_manifest = self.root / 'bad_manifest.sqlite'; shutil.copyfile(out, bad_manifest)
        m = json.loads(Path(str(out) + '.manifest.json').read_text(encoding='utf-8'))
        m['sha256'] = '0' * 64
        Path(str(bad_manifest) + '.manifest.json').write_text(json.dumps(m), encoding='utf-8')
        with self.assertRaises(DatabaseLifecycleError):
            database.restore(bad_manifest, self.root / 'dest2.sqlite')
        self.assertFalse((self.root / 'dest2.sqlite').exists())

        missing_manifest = self.root / 'no_manifest.sqlite'; shutil.copyfile(out, missing_manifest)
        with self.assertRaises(DatabaseLifecycleError):
            database.restore(out, self.root / 'dest3.sqlite', manifest_path=str(self.root / 'nope.json'))

    def test_legacy_backup_restore_and_future_refusal(self):
        legacy = self.root / 'legacy.sqlite'; make_legacy(self.db, legacy, drop_index=True)
        out = self.root / 'legacy-backup.sqlite'
        b = database.backup(legacy, out)
        self.assertEqual(b['manifest']['schema_version'], 0)
        self.assertEqual(b['manifest']['schema_state'], 'legacy_v0')
        restored = self.root / 'legacy-restored.sqlite'
        database.restore(out, restored)
        self.assertEqual(database.status(restored)['state'], 'legacy_v0')
        self.assertEqual(database.check(restored)['status'], 'PASS')

        future = self.root / 'future.sqlite'; shutil.copyfile(self.db, future)
        conn = sqlite3.connect(future); conn.execute('PRAGMA user_version = 99'); conn.commit(); conn.close()
        fout = self.root / 'future-backup.sqlite'
        database.backup(future, fout)
        with self.assertRaises(DatabaseLifecycleError):
            database.restore(fout, self.root / 'future-restored.sqlite')
        self.assertFalse((self.root / 'future-restored.sqlite').exists())


class P0HardeningTests(unittest.TestCase):
    """Regression tests for P0 hardening: schema validation, pre-commit verification, atomic init."""

    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.root = Path(self.t.name)

    def tearDown(self):
        self.t.cleanup()

    def _variant_db(self, name, transform=None, version=1, statements=None):
        stmts = statements if statements is not None else [
            vip_schema.RAW_DDL, vip_schema.FACTS_DDL, vip_schema.FACT_LOOKUP_DDL,
            vip_schema.FILINGS_DDL, vip_schema.RUNS_DDL, vip_schema.REVIEWS_DDL,
        ]
        if transform is not None:
            stmts = transform(list(stmts))
        path = self.root / name
        conn = sqlite3.connect(path)
        try:
            for stmt in stmts:
                conn.execute(stmt)
            conn.execute(f'PRAGMA user_version = {version}')
            conn.commit()
        finally:
            conn.close()
        return path

    def test_schema_rejects_foreign_key_mismatch(self):
        def bad_fk(stmts):
            stmts[1] = stmts[1].replace('REFERENCES raw(id)', 'REFERENCES filings(id)')
            return stmts
        for version in (1, 0):
            p = self._variant_db(f'bad_fk_{version}.sqlite', bad_fk, version=version)
            st = database.status(p)
            self.assertEqual(st['state'], 'unknown', st)
            self.assertFalse(st['supported'])
            self.assertTrue(any('foreign key' in x for x in st['problems']))
            before = database.file_sha256(p)
            with self.assertRaises(ValueError):
                Store(p)
            self.assertEqual(database.file_sha256(p), before)

    def test_schema_rejects_wrong_index_order_extra_index_views_triggers_and_defaults(self):
        def wrong_order(stmts):
            stmts[2] = 'CREATE INDEX fact_lookup ON facts(published,period,metric,symbol)'
            return stmts
        def extra_index(stmts):
            stmts.append('CREATE INDEX extra_idx ON facts(metric)')
            return stmts
        def with_view(stmts):
            stmts.append('CREATE VIEW v_extra AS SELECT 1')
            return stmts
        def with_trigger(stmts):
            stmts.append('CREATE TRIGGER t_extra AFTER INSERT ON raw BEGIN SELECT 1; END')
            return stmts
        def with_default(stmts):
            stmts[1] = stmts[1].replace('locator TEXT NOT NULL', "locator TEXT NOT NULL DEFAULT ''")
            return stmts
        cases = {
            'wrong_order': wrong_order, 'extra_index': extra_index, 'view': with_view,
            'trigger': with_trigger, 'default': with_default,
        }
        for name, transform in cases.items():
            for version in (1, 0):
                p = self._variant_db(f'{name}_{version}.sqlite', transform, version=version)
                st = database.status(p)
                self.assertEqual(st['state'], 'unknown', (name, version, st['problems']))
                self.assertFalse(st['supported'])

    def test_schema_rejects_sql_constraints_attributes_deferrable_and_index_direction(self):
        variants = {
            'unique_column': lambda st: [x.replace('provider TEXT NOT NULL', 'provider TEXT NOT NULL UNIQUE') if x == vip_schema.RAW_DDL else x for x in st],
            'check_constraint': lambda st: [x.replace('origin TEXT NOT NULL', "origin TEXT NOT NULL CHECK(origin IN ('network'))") if x == vip_schema.RAW_DDL else x for x in st],
            'collate_column': lambda st: [x.replace('symbol TEXT NOT NULL', 'symbol TEXT NOT NULL COLLATE NOCASE') if x == vip_schema.RAW_DDL else x for x in st],
            'deferrable_fk': lambda st: [x.replace('REFERENCES raw(id)', 'REFERENCES raw(id) DEFERRABLE INITIALLY DEFERRED') if x in (vip_schema.FACTS_DDL, vip_schema.FILINGS_DDL) else x for x in st],
            'index_desc': lambda st: [x.replace('facts(symbol,metric,period,published)', 'facts(symbol DESC,metric,period,published)') if x == vip_schema.FACT_LOOKUP_DDL else x for x in st],
            'index_collate': lambda st: [x.replace('facts(symbol,metric,period,published)', 'facts(symbol COLLATE NOCASE,metric,period,published)') if x == vip_schema.FACT_LOOKUP_DDL else x for x in st],
        }
        for name, transform in variants.items():
            for version in (1, 0):
                p = self._variant_db(f'attr_{name}_{version}.sqlite', transform, version=version)
                st = database.status(p)
                self.assertEqual(st['state'], 'unknown', (name, version, st['problems']))
                self.assertFalse(st['supported'])
                before = database.file_sha256(p)
                with self.assertRaises(ValueError):
                    Store(p)
                self.assertEqual(database.file_sha256(p), before)

    def test_schema_rejects_sqlitex_named_user_objects(self):
        def with_sqlitex_table(stmts):
            return stmts + ['CREATE TABLE sqliteX_tbl(x INTEGER)']
        def with_sqlitex_view(stmts):
            return stmts + ['CREATE VIEW sqliteX_view AS SELECT 1']
        for name, transform in (('table', with_sqlitex_table), ('view', with_sqlitex_view)):
            p = self._variant_db(f'sqlitex_{name}.sqlite', transform, version=1)
            st = database.status(p)
            self.assertEqual(st['state'], 'unknown', (name, st['problems']))
        # A database containing only a user object whose name starts with sqliteX must not be treated as blank.
        only = self._variant_db('sqlitex_only.sqlite', version=0, statements=['CREATE TABLE sqliteX_only(x INTEGER)'])
        st = database.status(only)
        self.assertEqual(st['state'], 'unknown')
        with self.assertRaises(SchemaRefusedError):
            database.migrate(only)

    def test_legacy_without_index_is_valid_but_wrong_index_is_unknown(self):
        legacy_ok = self._variant_db(
            'legacy_ok.sqlite', version=0,
            statements=[vip_schema.RAW_DDL, vip_schema.FACTS_DDL, vip_schema.FILINGS_DDL, vip_schema.RUNS_DDL])
        self.assertEqual(database.status(legacy_ok)['state'], 'legacy_v0')
        legacy_bad = self._variant_db(
            'legacy_bad.sqlite', version=0,
            statements=[vip_schema.RAW_DDL, vip_schema.FACTS_DDL,
                        'CREATE INDEX fact_lookup ON facts(metric)', vip_schema.FILINGS_DDL, vip_schema.RUNS_DDL])
        self.assertEqual(database.status(legacy_bad)['state'], 'unknown')

    def test_migration_content_failure_detected_before_commit_and_rolled_back(self):
        current = self.root / 'current.sqlite'; populate(current)
        legacy = self.root / 'legacy.sqlite'; make_legacy(current, legacy, drop_reviews=True, drop_index=True)
        before_rows = dump_rows(legacy)

        def corrupt(conn):
            vip_schema_mod = __import__('vip.database', fromlist=['MIGRATIONS'])
            vip_schema_mod.MIGRATIONS[0].apply(conn)
            conn.execute('UPDATE facts SET value = value + 1 WHERE rowid = (SELECT MIN(rowid) FROM facts)')

        bad = Migration(0, 1, 'corrupt_fact_value', corrupt)
        with self.assertRaises(DatabaseLifecycleError) as ctx:
            database.migrate(legacy, backup_out=str(self.root / 'pre-bad.sqlite'), migrations=(bad, database.MIGRATIONS[1], database.MIGRATIONS[2]))
        self.assertIn('record integrity', str(ctx.exception))
        st = database.status(legacy)
        self.assertEqual((st['state'], st['user_version']), ('legacy_v0', 0))
        self.assertNotIn('reviews', st['tables']); self.assertNotIn('fact_lookup', st['indexes'])
        self.assertEqual(dump_rows(legacy), before_rows)
        self.assertEqual(database.check(legacy)['status'], 'PASS')
        self.assertTrue((self.root / 'pre-bad.sqlite').is_file())

    def test_migration_fk_failure_detected_before_commit_and_rolled_back(self):
        current = self.root / 'current.sqlite'; populate(current)
        legacy = self.root / 'legacy.sqlite'; make_legacy(current, legacy, drop_reviews=True, drop_index=True)
        before_rows = dump_rows(legacy)

        def orphan_fact(conn):
            database.MIGRATIONS[0].apply(conn)
            conn.execute('PRAGMA defer_foreign_keys = ON')
            conn.execute('DELETE FROM raw WHERE id = (SELECT raw_id FROM facts ORDER BY raw_id LIMIT 1)')

        bad = Migration(0, 1, 'orphan_fact_fk', orphan_fact)
        with self.assertRaises(DatabaseLifecycleError) as ctx:
            database.migrate(legacy, backup_out=str(self.root / 'pre-fk.sqlite'), migrations=(bad, database.MIGRATIONS[1], database.MIGRATIONS[2]))
        self.assertIn('foreign key', str(ctx.exception))
        st = database.status(legacy)
        self.assertEqual((st['state'], st['user_version']), ('legacy_v0', 0))
        self.assertNotIn('reviews', st['tables']); self.assertNotIn('fact_lookup', st['indexes'])
        self.assertEqual(dump_rows(legacy), before_rows)

    def test_migration_structural_anomaly_detected_before_commit_and_rolled_back(self):
        current = self.root / 'current.sqlite'; populate(current)
        legacy = self.root / 'legacy.sqlite'; make_legacy(current, legacy, drop_reviews=True, drop_index=True)

        def unexpected_table(conn):
            database.MIGRATIONS[0].apply(conn)
            conn.execute('CREATE TABLE unexpected_schema_object(x INTEGER)')

        bad = Migration(0, 1, 'unexpected_table', unexpected_table)
        with self.assertRaises(DatabaseLifecycleError):
            database.migrate(legacy, backup_out=str(self.root / 'pre-struct.sqlite'), migrations=(bad, database.MIGRATIONS[1], database.MIGRATIONS[2]))
        st = database.status(legacy)
        self.assertEqual((st['state'], st['user_version']), ('legacy_v0', 0))
        self.assertNotIn('unexpected_schema_object', st['tables'])
        self.assertNotIn('reviews', st['tables']); self.assertNotIn('fact_lookup', st['indexes'])

    def test_blank_initialization_is_atomic_on_failure(self):
        blank = self.root / 'blank.sqlite'; blank.touch()
        real_create = database.create_current_schema

        def partial_create(conn):
            conn.execute(vip_schema.RAW_DDL)
            conn.execute(vip_schema.FACTS_DDL)
            raise RuntimeError('injected partial initialization failure')

        with patch('vip.database.create_current_schema', side_effect=partial_create):
            with self.assertRaises(DatabaseLifecycleError):
                database.migrate(blank)
        st = database.status(blank)
        self.assertEqual(st['state'], 'blank')
        self.assertEqual(st['tables'], [])
        self.assertEqual(st['user_version'], 0)

        with patch('vip.database._verify_transaction_state', side_effect=DatabaseLifecycleError('injected verify failure')):
            with self.assertRaises(DatabaseLifecycleError):
                database.migrate(blank)
        st = database.status(blank)
        self.assertEqual((st['state'], st['tables'], st['user_version']), ('blank', [], 0))

        # Store blank initialization must also be atomic.
        from vip.v3 import store as store_module
        real_store_create = store_module.create_current_schema

        def partial_store_create(conn):
            conn.execute(vip_schema.RAW_DDL)
            raise RuntimeError('injected store init failure')

        with patch('vip.v3.store.create_current_schema', side_effect=partial_store_create):
            with self.assertRaises(RuntimeError):
                Store(blank)
        st = database.status(blank)
        self.assertEqual((st['state'], st['tables'], st['user_version']), ('blank', [], 0))

        # Failure in the post-DDL pre-commit verification path must also roll back.
        def create_then_anomaly(conn):
            real_store_create(conn)
            conn.execute('CREATE VIEW unexpected_view AS SELECT 1')
        with patch('vip.v3.store.create_current_schema', side_effect=create_then_anomaly):
            with self.assertRaises(ValueError):
                Store(blank)
        st = database.status(blank)
        self.assertEqual((st['state'], st['tables'], st['user_version']), ('blank', [], 0))

        # Normal initialization after the failed attempts succeeds atomically.
        with Store(blank) as s:
            self.assertEqual((s.schema_state, s.schema_version), ('current_v3', CURRENT_SCHEMA_VERSION))
        self.assertEqual(database.status(blank)['state'], 'current_v3')

class DatabaseCLITests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.root = Path(self.t.name)
        self.env = subprocess_env()

    def tearDown(self):
        self.t.cleanup()

    def _run(self, args, env=None):
        return subprocess.run([sys.executable, '-m', 'vip', *args], cwd=str(ROOT), text=True,
                              capture_output=True, env=env or self.env)

    def test_db_cli_status_check_migrate_backup_restore(self):
        current = self.root / 'current.sqlite'; populate(current, with_review=True)
        legacy = self.root / 'legacy.sqlite'; make_legacy(current, legacy, drop_reviews=True)
        before = database.file_sha256(legacy)

        r = self._run(['--db', str(legacy), 'db', 'status'])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)['state'], 'legacy_v0')

        r = self._run(['db', 'status', '--db', str(legacy)])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

        r = self._run(['db', 'migrate', '--db', str(legacy), '--dry-run'])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(json.loads(r.stdout)['would_modify'])
        self.assertEqual(database.file_sha256(legacy), before)

        backup_out = self.root / 'pre.sqlite'
        r = self._run(['db', 'migrate', '--db', str(legacy), '--backup-out', str(backup_out)])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)['schema_version'], CURRENT_SCHEMA_VERSION)
        self.assertTrue(backup_out.is_file())
        self.assertEqual(json.loads(self._run(['db', 'check', '--db', str(legacy)]).stdout)['status'], 'PASS')

        r = self._run(['db', 'backup', '--db', str(legacy), '--out', str(self.root / 'cli-backup.sqlite')])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)['manifest']['schema_version'], CURRENT_SCHEMA_VERSION)
        restored = self.root / 'cli-restored.sqlite'
        r = self._run(['db', 'restore', str(self.root / 'cli-backup.sqlite'), '--out', str(restored)])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(database.check(restored)['status'], 'PASS')

    def test_db_cli_exit_codes_and_refusals(self):
        unknown = self.root / 'unknown.sqlite'
        conn = sqlite3.connect(unknown); conn.execute('CREATE TABLE mystery(x)'); conn.commit(); conn.close()
        before = database.file_sha256(unknown)
        r = self._run(['db', 'status', '--db', str(unknown)])
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)['state'], 'unknown')
        r = self._run(['db', 'migrate', '--db', str(unknown)])
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)['status'], 'REFUSED')
        self.assertEqual(database.file_sha256(unknown), before)

        missing = self.root / 'missing.sqlite'
        r = self._run(['db', 'status', '--db', str(missing)])
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)['state'], 'missing')
        self.assertFalse(missing.exists())

        current = self.root / 'current.sqlite'; populate(current)
        out = self.root / 'backup.sqlite'; self.assertEqual(self._run(['db', 'backup', '--db', str(current), '--out', str(out)]).returncode, 0)
        r = self._run(['db', 'backup', '--db', str(current), '--out', str(out)])
        self.assertEqual(r.returncode, 1)

    def test_db_cli_resolves_database_from_config_and_env(self):
        current = self.root / 'current.sqlite'; populate(current)
        cfg = self.root / 'config.json'; cfg.write_text(json.dumps({'db_path': str(current)}), encoding='utf-8')
        env = subprocess_env(); env.pop('VIP_DB', None); env.pop('VIP_CONFIG', None)
        r = self._run(['db', 'status', '--config', str(cfg)], env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)['state'], 'current_v3')
        missing = self.root / 'env.sqlite'
        r = self._run(['db', 'status', '--config', str(cfg)], env | {'VIP_DB': str(missing)})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)['state'], 'missing')

    def test_db_commands_not_exposed_to_mcp(self):
        from vip.v3.tools import TOOLS
        self.assertGreaterEqual(len(TOOLS), 42)
        self.assertFalse(any(name.startswith('db_') or name == 'db' for name in TOOLS))


if __name__ == '__main__':
    unittest.main()
