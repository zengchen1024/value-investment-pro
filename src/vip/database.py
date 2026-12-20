"""Database lifecycle management: schema status, integrity checks, backup, restore, migrations.

All inspection, status, check and migration dry-run operations open SQLite in
read-only mode and never modify the inspected database. Backups use SQLite's
online backup API (never a naive copy of a live database file). Migration is
transactional, backs up first, and rolls back on any failure.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

from . import API_VERSION, MODEL_VERSION, PACKAGE_VERSION
from .schema import (CURRENT_SCHEMA_VERSION, WORKFLOW_STAGE_NAMES, WORKFLOW_STAGE_STATUSES, workflow_stage_digest,
                     FACT_LOOKUP_DDL, REVIEWS_DDL, RAW_OBSERVATIONS_DDL,
                     SNAPSHOTS_DDL, SNAPSHOT_FACTS_DDL, RUN_SNAPSHOTS_DDL,
                     WORKFLOWS_DDL, WORKFLOW_STAGES_DDL, ARTIFACTS_DDL,
                     classify_connection, create_current_schema, read_schema_objects)


class DatabaseLifecycleError(ValueError):
    """Operational database lifecycle error (invalid path, checksum mismatch, etc.)."""


class SchemaRefusedError(DatabaseLifecycleError):
    """The database schema is unknown or newer than this software supports."""

    def __init__(self, message, state=None, user_version=None):
        super().__init__(message)
        self.state = state
        self.user_version = user_version


@dataclass(frozen=True)
class Migration:
    from_version: int
    to_version: int
    name: str
    apply: object  # callable(sqlite3.Connection) -> None


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _quote(name):
    return '"' + str(name).replace('"', '""') + '"'


def file_sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _connect_readonly(path):
    uri = Path(path).resolve().as_uri() + '?mode=ro'
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA busy_timeout=5000')
    return conn


def _inspect_path(path):
    p = Path(path)
    if not p.exists():
        return {'exists': False, 'size_bytes': 0, 'state': 'missing', 'user_version': None,
                'schema_version': None, 'current_schema_version': CURRENT_SCHEMA_VERSION,
                'supported': False, 'migration_required': False, 'tables': [], 'indexes': [],
                'problems': ['database file not found']}
    if p.is_dir():
        raise DatabaseLifecycleError('database path is a directory: ' + str(p))
    size = p.stat().st_size
    if size == 0:
        return {'exists': True, 'size_bytes': 0, 'state': 'blank', 'user_version': 0,
                'schema_version': 0, 'current_schema_version': CURRENT_SCHEMA_VERSION,
                'supported': True, 'migration_required': True, 'tables': [], 'indexes': [],
                'problems': []}
    try:
        conn = _connect_readonly(p)
        try:
            info = classify_connection(conn)
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        return {'exists': True, 'size_bytes': size, 'state': 'unknown', 'user_version': None,
                'schema_version': None, 'current_schema_version': CURRENT_SCHEMA_VERSION,
                'supported': False, 'migration_required': False, 'tables': [], 'indexes': [],
                'problems': ['unreadable or corrupt database: ' + str(exc)]}
    info['exists'] = True
    info['size_bytes'] = size
    return info


def _table_counts(conn, tables):
    return {table: int(conn.execute(f'SELECT COUNT(*) FROM {_quote(table)}').fetchone()[0])
            for table in tables}


def _integrity_check(conn):
    rows = [str(r[0]) for r in conn.execute('PRAGMA integrity_check')]
    return ','.join(rows) if rows else 'no result', (rows == ['ok'])


def _as_bytes(value):
    if value is None:
        return b''
    if isinstance(value, bytes):
        return value
    if isinstance(value, memoryview):
        return bytes(value)
    if isinstance(value, str):
        return value.encode('utf-8', 'surrogateescape')
    return bytes(value)


def _verify_content(conn, tables):
    """Verify stored record hashes and identities without modifying anything."""
    counts = _table_counts(conn, tables)
    mismatches = []
    checked = {'raw_checked': 0, 'facts_checked': 0, 'runs_checked': 0, 'reviews_checked': 0}

    def mismatch(table, record_id, reason):
        if len(mismatches) < 50:
            mismatches.append({'table': table, 'id': record_id, 'reason': reason})

    total_mismatch = 0

    def bad(table, record_id, reason):
        nonlocal total_mismatch
        total_mismatch += 1
        mismatch(table, record_id, reason)

    if 'raw' in tables:
        for row in conn.execute('SELECT id, provider, kind, symbol, url, origin, digest, body FROM raw'):
            checked['raw_checked'] += 1
            body = _as_bytes(row['body'])
            if hashlib.sha256(body).hexdigest() != row['digest']:
                bad('raw', row['id'], 'body digest mismatch')
            identity = hashlib.sha256(json.dumps(
                [row['provider'], row['kind'], row['symbol'], row['url'], row['origin'], row['digest']],
                sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()).hexdigest()
            if identity != row['id']:
                bad('raw', row['id'], 'raw identity mismatch')
    if 'facts' in tables:
        for row in conn.execute('SELECT * FROM facts'):
            checked['facts_checked'] += 1
            fact = {
                'symbol': row['symbol'], 'metric': row['metric'], 'period': row['period'],
                'published': row['published'], 'scope': row['scope'], 'unit': row['unit'],
                'value': float(row['value']), 'raw_value': str(row['raw_value']),
                'raw_unit': row['raw_unit'], 'locator': row['locator'],
            }
            identity = hashlib.sha256(json.dumps(
                [row['raw_id'], fact], sort_keys=True, ensure_ascii=False, allow_nan=False,
                separators=(',', ':')).encode()).hexdigest()
            if identity != row['id']:
                bad('facts', row['id'], 'fact identity mismatch')
    if 'runs' in tables:
        for row in conn.execute('SELECT id, body FROM runs'):
            checked['runs_checked'] += 1
            body = _as_bytes(row['body'])
            if hashlib.sha256(body).hexdigest() != row['id']:
                bad('runs', row['id'], 'run body hash mismatch')
            try:
                json.loads(body.decode('utf-8'))
            except Exception:
                bad('runs', row['id'], 'run body is not valid JSON')
    if 'reviews' in tables:
        for row in conn.execute('SELECT case_id, body, digest FROM reviews'):
            checked['reviews_checked'] += 1
            body = _as_bytes(row['body'])
            if hashlib.sha256(body).hexdigest() != row['digest']:
                bad('reviews', row['case_id'], 'review digest mismatch')
            try:
                json.loads(body.decode('utf-8'))
            except Exception:
                bad('reviews', row['case_id'], 'review body is not valid JSON')
    if 'raw_observations' in tables:
        checked['raw_observations_checked'] = 0
        seen_obs = set()
        allowed_quality = ('exact', 'inferred_from_last_retrieved')
        for row in conn.execute('SELECT raw_id, first_retrieved, last_retrieved, first_retrieved_quality FROM raw_observations'):
            checked['raw_observations_checked'] += 1
            seen_obs.add(row['raw_id'])
            if not row['first_retrieved'] or not row['last_retrieved']:
                bad('raw_observations', row['raw_id'], 'missing observation timestamps')
            elif str(row['first_retrieved']) > str(row['last_retrieved']):
                bad('raw_observations', row['raw_id'], 'first_retrieved after last_retrieved')
            if row['first_retrieved_quality'] not in allowed_quality:
                bad('raw_observations', row['raw_id'], 'invalid first_retrieved_quality')
        if 'raw' in tables:
            for row in conn.execute('SELECT id, retrieved FROM raw'):
                if row['id'] not in seen_obs:
                    bad('raw_observations', row['id'], 'missing raw observation row')
                    continue
                obs = conn.execute('SELECT last_retrieved FROM raw_observations WHERE raw_id=?', (row['id'],)).fetchone()
                if obs is not None and str(obs['last_retrieved']) != str(row['retrieved']):
                    bad('raw_observations', row['id'], 'last_retrieved differs from raw.retrieved')
    if 'snapshots' in tables:
        from .v3.store import snapshot_content_id
        checked['snapshots_checked'] = 0
        bodies = {}
        for row in conn.execute('SELECT snapshot_id, symbol, cutoff, body, digest FROM snapshots'):
            checked['snapshots_checked'] += 1
            body = _as_bytes(row['body'])
            if hashlib.sha256(body).hexdigest() != row['digest']:
                bad('snapshots', row['snapshot_id'], 'snapshot body digest mismatch')
            try:
                parsed = json.loads(body.decode('utf-8'))
            except Exception:
                bad('snapshots', row['snapshot_id'], 'snapshot body is not valid JSON')
                continue
            if not isinstance(parsed, dict):
                bad('snapshots', row['snapshot_id'], 'snapshot body must be a JSON object')
                continue
            bodies[row['snapshot_id']] = parsed
            if parsed.get('snapshot_id') != row['snapshot_id'] or parsed.get('symbol') != row['symbol'] or parsed.get('cutoff') != row['cutoff']:
                bad('snapshots', row['snapshot_id'], 'snapshot identity/header mismatch')
            facts = parsed.get('facts')
            if not isinstance(facts, list) or any(not isinstance(f, dict) or not isinstance(f.get('id'), str)
                                                  or type(f.get('value')) not in (int, float) for f in facts):
                bad('snapshots', row['snapshot_id'], 'snapshot facts malformed')
                continue
            try:
                expected_id = snapshot_content_id(parsed)
            except Exception:
                bad('snapshots', row['snapshot_id'], 'snapshot content payload malformed')
                continue
            if expected_id != row['snapshot_id']:
                bad('snapshots', row['snapshot_id'], 'snapshot content ID mismatch')
    if 'workflows' in tables:
        checked['workflows_checked'] = 0
        for row in conn.execute('SELECT id, idempotency_key, symbol, cutoff, request_digest, status, body, digest FROM workflows'):
            checked['workflows_checked'] += 1
            body = _as_bytes(row['body'])
            if hashlib.sha256(body).hexdigest() != row['digest']:
                bad('workflows', row['id'], 'workflow body digest mismatch')
            try:
                parsed = json.loads(body.decode('utf-8'))
            except Exception:
                bad('workflows', row['id'], 'workflow body is not valid JSON')
                continue
            if not isinstance(parsed, dict) or parsed.get('workflow_id') != row['id']:
                bad('workflows', row['id'], 'workflow identity mismatch')
            elif (parsed.get('idempotency_key') != row['idempotency_key']
                  or parsed.get('symbol') != row['symbol'] or parsed.get('cutoff') != row['cutoff']
                  or parsed.get('request_digest') != row['request_digest']
                  or parsed.get('status') != row['status']):
                bad('workflows', row['id'], 'workflow header/body mismatch')
    if 'artifacts' in tables:
        checked['artifacts_checked'] = 0
        for row in conn.execute('SELECT id, media_type, sha256, body FROM artifacts'):
            checked['artifacts_checked'] += 1
            body = _as_bytes(row['body'])
            digest = hashlib.sha256(body).hexdigest()
            if digest != row['sha256']:
                bad('artifacts', row['id'], 'artifact body digest mismatch')
            expected_id = hashlib.sha256(json.dumps(
                {'media_type': row['media_type'], 'sha256': digest},
                sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()).hexdigest()
            if expected_id != row['id']:
                bad('artifacts', row['id'], 'artifact content ID mismatch')
    if 'workflow_stages' in tables:
        checked['workflow_stages_checked'] = 0
        for row in conn.execute('SELECT workflow_id, stage, attempt, status, input_digest, input_artifacts, '
                                'output_artifacts, log, error, started, finished, digest FROM workflow_stages'):
            checked['workflow_stages_checked'] += 1
            label = f"{row['workflow_id']}/{row['stage']}/{row['attempt']}"
            try:
                attempt = int(row['attempt'])
            except Exception:
                bad('workflow_stages', label, 'stage attempt is not an integer')
                continue
            if attempt < 1:
                bad('workflow_stages', label, 'stage attempt must be >= 1')
            if row['stage'] not in WORKFLOW_STAGE_NAMES:
                bad('workflow_stages', label, 'unknown stage name')
            if row['status'] not in WORKFLOW_STAGE_STATUSES:
                bad('workflow_stages', label, 'invalid stage status')
            if row['status'] == 'SKIPPED' and row['stage'] != 'NEEDS_REVIEW':
                bad('workflow_stages', label, 'SKIPPED is only allowed for NEEDS_REVIEW')
            parsed = {}
            for field in ('input_artifacts', 'output_artifacts', 'log'):
                try:
                    value = json.loads(row[field])
                except Exception:
                    bad('workflow_stages', label, f'stage {field} is not valid JSON')
                    continue
                if not isinstance(value, list):
                    bad('workflow_stages', label, f'stage {field} must be a list')
                    continue
                if field != 'log' and not all(isinstance(x, str) for x in value):
                    bad('workflow_stages', label, f'stage {field} must be a string list')
                    continue
                if field == 'log' and not all(isinstance(x, str) for x in value):
                    bad('workflow_stages', label, 'stage log must be strings')
                    continue
                parsed[field] = value
            if len(parsed) == 3:
                try:
                    expected = workflow_stage_digest(row['workflow_id'], row['stage'], attempt, row['status'],
                                                     row['input_digest'], parsed['input_artifacts'],
                                                     parsed['output_artifacts'], parsed['log'], row['error'],
                                                     row['started'], row['finished'])
                except Exception:
                    expected = None
                if expected != row['digest']:
                    bad('workflow_stages', label, 'stage row digest mismatch')
    if 'snapshot_facts' in tables:
        checked['snapshot_facts_checked'] = 0
        by_snapshot = {}
        for row in conn.execute('SELECT snapshot_id, fact_id, metric, period, scope, unit, value FROM snapshot_facts'):
            checked['snapshot_facts_checked'] += 1
            by_snapshot.setdefault(row['snapshot_id'], []).append(dict(row))
        if 'facts' in tables:
            for sid, items in by_snapshot.items():
                for item in items:
                    fact_row = conn.execute('SELECT metric, period, scope, unit, value FROM facts WHERE id=?', (item['fact_id'],)).fetchone()
                    if fact_row is None:
                        bad('snapshot_facts', sid, 'snapshot fact ID missing in facts table: ' + str(item['fact_id']))
                    elif (fact_row['metric'] != item['metric'] or fact_row['period'] != item['period']
                          or fact_row['scope'] != item['scope'] or fact_row['unit'] != item['unit']
                          or abs(float(fact_row['value']) - float(item['value'])) > 1e-12):
                        bad('snapshot_facts', sid, 'snapshot fact differs from archived fact: ' + str(item['fact_id']))
        if 'snapshots' in tables:
            for sid, parsed in bodies.items():
                facts = parsed.get('facts')
                if not isinstance(facts, list) or any(not isinstance(f, dict) or 'id' not in f or 'metric' not in f
                                                      or 'period' not in f or 'scope' not in f or 'unit' not in f
                                                      or 'value' not in f for f in facts):
                    continue
                expected = {f.get('id'): f for f in facts}
                got = {r['fact_id']: r for r in by_snapshot.get(sid, [])}
                if set(expected) != set(got):
                    bad('snapshot_facts', sid, 'snapshot fact ID set mismatch')
                    continue
                for fid, fact in expected.items():
                    row = got[fid]
                    try:
                        val_ok = abs(float(row['value']) - float(fact.get('value'))) <= 1e-12
                    except Exception:
                        val_ok = False
                    if (row['metric'] != fact.get('metric') or row['period'] != fact.get('period')
                            or row['scope'] != fact.get('scope') or row['unit'] != fact.get('unit')
                            or not val_ok):
                        bad('snapshot_facts', sid, 'snapshot fact metadata/value mismatch: ' + str(fid))
    if 'run_snapshots' in tables:
        checked['run_snapshots_checked'] = 0
        for row in conn.execute('SELECT run_id, snapshot_id FROM run_snapshots'):
            checked['run_snapshots_checked'] += 1
            if 'runs' in tables and conn.execute('SELECT 1 FROM runs WHERE id=?', (row['run_id'],)).fetchone() is None:
                bad('run_snapshots', row['run_id'], 'missing run')
            if 'snapshots' in tables and conn.execute('SELECT 1 FROM snapshots WHERE snapshot_id=?', (row['snapshot_id'],)).fetchone() is None:
                bad('run_snapshots', row['run_id'], 'missing snapshot')
    checked['mismatch_count'] = total_mismatch
    checked['mismatches'] = mismatches
    return counts, checked


def status(path):
    """Return read-only schema/status information for a database path."""
    info = _inspect_path(path)
    ok = bool(info['exists'] and info['supported'])
    result = {
        'status': 'OK' if ok else ('MISSING' if info['state'] == 'missing' else 'UNSUPPORTED'),
        'ok': ok,
        'path': str(Path(path)),
        'exists': info['exists'],
        'size_bytes': info['size_bytes'],
        'state': info['state'],
        'user_version': info['user_version'],
        'schema_version': info['schema_version'],
        'current_schema_version': CURRENT_SCHEMA_VERSION,
        'supported': info['supported'],
        'migration_required': info['migration_required'],
        'tables': info['tables'],
        'indexes': info['indexes'],
        'problems': info['problems'],
        'package_version': PACKAGE_VERSION,
        'api_version': API_VERSION,
        'model_version': MODEL_VERSION,
    }
    return result


def check(path):
    """Read-only integrity, schema and record-hash verification."""
    p = Path(path)
    info = _inspect_path(p)
    base = {
        'status': 'FAIL', 'ok': False, 'path': str(p), 'state': info['state'],
        'schema_version': info['schema_version'], 'user_version': info['user_version'],
        'current_schema_version': CURRENT_SCHEMA_VERSION, 'supported': info['supported'],
        'migration_required': info['migration_required'],
        'package_version': PACKAGE_VERSION, 'api_version': API_VERSION, 'model_version': MODEL_VERSION,
        'warnings': [], 'errors': [],
    }
    if not info['exists']:
        base['errors'] = ['database file not found']
        return base
    if not info['supported']:
        base['errors'] = list(info['problems']) or ['unsupported database schema']
        return base
    tables = info['tables']
    base['state'] = info['state']
    try:
        conn = _connect_readonly(p)
    except sqlite3.DatabaseError as exc:
        base['errors'] = ['unreadable or corrupt database: ' + str(exc)]
        return base
    try:
        integrity, integrity_ok = _integrity_check(conn)
        fk = [list(r) for r in conn.execute('PRAGMA foreign_key_check')]
        counts, hashes = _verify_content(conn, tables)
    except sqlite3.DatabaseError as exc:
        base['errors'] = ['unreadable or corrupt database: ' + str(exc)]
        return base
    finally:
        conn.close()
    errors = []
    if not integrity_ok:
        errors.append('integrity_check failed: ' + integrity)
    if fk:
        errors.append(f'foreign key violations: {len(fk)}')
    if hashes['mismatch_count']:
        errors.append(f'record hash/identity mismatches: {hashes["mismatch_count"]}')
    warnings = list(info['problems'])
    if info['state'] == 'blank':
        warnings.append('blank database (no schema initialized yet); run vip db migrate')
    if info['state'] == 'legacy_v0':
        warnings.append('legacy schema v0; run vip db migrate to upgrade to version ' + str(CURRENT_SCHEMA_VERSION))
    if info['state'] == 'legacy_v1':
        warnings.append('schema v1 requires explicit migration to version ' + str(CURRENT_SCHEMA_VERSION) + ' for observation times, persisted snapshots and workflows')
    if info['state'] == 'legacy_v2':
        warnings.append('schema v2 requires explicit migration to version ' + str(CURRENT_SCHEMA_VERSION) + ' for persistent research workflows and artifacts')
    ok = not errors
    base.update({
        'status': 'PASS' if ok else 'FAIL',
        'ok': ok,
        'integrity_check': integrity,
        'foreign_key_violations': fk[:20],
        'table_counts': counts,
        'hashes': hashes,
        'warnings': warnings,
        'errors': errors,
    })
    return base


def backup(source, out_path):
    """Create a consistent SQLite online backup and a verifiable manifest JSON."""
    src = Path(source)
    out = Path(out_path)
    manifest_path = Path(str(out) + '.manifest.json')
    if not src.exists() or not src.is_file():
        raise DatabaseLifecycleError('source database not found: ' + str(src))
    if out.exists():
        raise DatabaseLifecycleError('refusing to overwrite existing backup file: ' + str(out))
    if manifest_path.exists():
        raise DatabaseLifecycleError('refusing to overwrite existing manifest file: ' + str(manifest_path))
    source_info = _inspect_path(src)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix='.' + out.name + '.', suffix='.backup.tmp', dir=str(out.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    manifest_tmp = None
    try:
        try:
            src_conn = _connect_readonly(src)
            dst_conn = sqlite3.connect(str(tmp), timeout=10)
            try:
                dst_conn.execute('PRAGMA busy_timeout=5000')
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
                src_conn.close()
        except sqlite3.DatabaseError as exc:
            raise DatabaseLifecycleError('online backup failed: ' + str(exc)) from None
        backup_info = _inspect_path(tmp)
        conn = _connect_readonly(tmp)
        try:
            integrity, integrity_ok = _integrity_check(conn)
            counts = _table_counts(conn, backup_info['tables'])
        finally:
            conn.close()
        if not integrity_ok:
            raise DatabaseLifecycleError('backup integrity check failed: ' + integrity)
        digest = file_sha256(tmp)
        size = tmp.stat().st_size
        manifest = {
            'manifest_version': 1,
            'backup_format': 'sqlite3-backup-api',
            'created_at': _utc_now(),
            'package_version': PACKAGE_VERSION,
            'api_version': API_VERSION,
            'model_version': MODEL_VERSION,
            'schema_version': backup_info['schema_version'],
            'schema_state': backup_info['state'],
            'source_state': source_info['state'],
            'source_user_version': source_info['user_version'],
            'source_file': str(src),
            'backup_file': str(out),
            'size_bytes': size,
            'sha256': digest,
            'integrity_check': integrity,
            'table_counts': counts,
        }
        fd2, mt = tempfile.mkstemp(prefix='.' + manifest_path.name + '.', suffix='.tmp', dir=str(out.parent))
        os.close(fd2)
        manifest_tmp = Path(mt)
        manifest_tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        if out.exists() or manifest_path.exists():
            raise DatabaseLifecycleError('backup destination appeared concurrently: ' + str(out))
        os.replace(tmp, out)
        try:
            os.replace(manifest_tmp, manifest_path)
        except Exception:
            try:
                out.unlink()
            except OSError:
                pass
            raise
        return {'status': 'OK', 'backup_file': str(out), 'manifest_file': str(manifest_path), 'manifest': manifest}
    finally:
        for leftover in (tmp, manifest_tmp):
            if leftover is not None and leftover.exists():
                try:
                    leftover.unlink()
                except OSError:
                    pass


def restore(backup_path, out_path, manifest_path=None):
    """Restore a verified backup to a NEW path; never overwrite an existing file."""
    bp = Path(backup_path)
    out = Path(out_path)
    mp = Path(manifest_path) if manifest_path else Path(str(bp) + '.manifest.json')
    if not bp.exists() or not bp.is_file():
        raise DatabaseLifecycleError('backup file not found: ' + str(bp))
    if not mp.exists() or not mp.is_file():
        raise DatabaseLifecycleError('backup manifest not found: ' + str(mp))
    try:
        manifest = json.loads(mp.read_text(encoding='utf-8'))
    except Exception as exc:
        raise DatabaseLifecycleError('backup manifest is not valid JSON: ' + str(exc)) from None
    if not isinstance(manifest, dict):
        raise DatabaseLifecycleError('backup manifest must be a JSON object')
    required = ('schema_version', 'package_version', 'created_at', 'size_bytes', 'sha256', 'integrity_check')
    missing = [k for k in required if k not in manifest]
    if missing:
        raise DatabaseLifecycleError(f'backup manifest missing fields: {missing}')
    actual_sha = file_sha256(bp)
    actual_size = bp.stat().st_size
    if actual_size != manifest['size_bytes']:
        raise DatabaseLifecycleError(f'backup size mismatch: file={actual_size} manifest={manifest["size_bytes"]}')
    if actual_sha != manifest['sha256']:
        raise DatabaseLifecycleError('backup SHA-256 mismatch; refusing restore')
    if manifest.get('integrity_check') != 'ok':
        raise DatabaseLifecycleError('backup manifest integrity_check is not ok')
    info = _inspect_path(bp)
    if info['state'] not in ('legacy_v0', 'legacy_v1', 'legacy_v2', 'current_v3') or not info['supported']:
        raise DatabaseLifecycleError(f"backup schema state '{info['state']}' is not restorable by this software")
    if manifest['schema_version'] != info['user_version']:
        raise DatabaseLifecycleError('manifest schema_version does not match backup database')
    if 'schema_state' in manifest and manifest['schema_state'] != info['state']:
        raise DatabaseLifecycleError('manifest schema_state does not match backup database')
    conn = _connect_readonly(bp)
    try:
        integrity, integrity_ok = _integrity_check(conn)
    finally:
        conn.close()
    if not integrity_ok:
        raise DatabaseLifecycleError('backup integrity_check failed: ' + integrity)
    if out.exists():
        raise DatabaseLifecycleError('refusing to overwrite existing destination: ' + str(out))
    if out.resolve() == bp.resolve():
        raise DatabaseLifecycleError('restore destination must differ from backup file')
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix='.' + out.name + '.', suffix='.restore.tmp', dir=str(out.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        shutil.copyfile(bp, tmp)
        if file_sha256(tmp) != actual_sha:
            raise DatabaseLifecycleError('restored copy hash mismatch')
        cinfo = _inspect_path(tmp)
        if cinfo['state'] != info['state'] or cinfo['user_version'] != info['user_version']:
            raise DatabaseLifecycleError('restored copy schema mismatch')
        cconn = _connect_readonly(tmp)
        try:
            cintegrity, cok = _integrity_check(cconn)
        finally:
            cconn.close()
        if not cok:
            raise DatabaseLifecycleError('restored copy integrity_check failed: ' + cintegrity)
        if out.exists():
            raise DatabaseLifecycleError('refusing to overwrite existing destination: ' + str(out))
        os.replace(tmp, out)
        return {
            'status': 'OK',
            'restored_to': str(out),
            'backup_file': str(bp),
            'manifest_file': str(mp),
            'size_bytes': actual_size,
            'sha256': actual_sha,
            'schema_version': info['user_version'],
            'schema_state': info['state'],
            'integrity_check': integrity,
            'package_version': PACKAGE_VERSION,
        }
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _migration_0_to_1(conn):
    tables, indexes, _ = read_schema_objects(conn)
    if 'reviews' not in tables:
        conn.execute(REVIEWS_DDL)
    if 'fact_lookup' not in indexes:
        conn.execute(FACT_LOOKUP_DDL)


def _migration_1_to_2(conn):
    tables, _, _ = read_schema_objects(conn)
    for name, ddl in (('raw_observations', RAW_OBSERVATIONS_DDL),
                      ('snapshots', SNAPSHOTS_DDL),
                      ('snapshot_facts', SNAPSHOT_FACTS_DDL),
                      ('run_snapshots', RUN_SNAPSHOTS_DDL)):
        if name in tables:
            raise DatabaseLifecycleError(f'migration 1->2: unexpected pre-existing table {name}')
        conn.execute(ddl)
    conn.execute("INSERT INTO raw_observations(raw_id, first_retrieved, last_retrieved, first_retrieved_quality) "
                 "SELECT id, retrieved, retrieved, 'inferred_from_last_retrieved' FROM raw")


def _migration_2_to_3(conn):
    tables, _, _ = read_schema_objects(conn)
    for name, ddl in (('workflows', WORKFLOWS_DDL),
                      ('workflow_stages', WORKFLOW_STAGES_DDL),
                      ('artifacts', ARTIFACTS_DDL)):
        if name in tables:
            raise DatabaseLifecycleError(f'migration 2->3: unexpected pre-existing table {name}')
        conn.execute(ddl)


MIGRATIONS = (
    Migration(0, 1, 'v1_baseline_schema', _migration_0_to_1),
    Migration(1, 2, 'v2_observation_times_and_persisted_snapshots', _migration_1_to_2),
    Migration(2, 3, 'v3_workflows_stages_and_artifacts', _migration_2_to_3),
)


def _pending_migrations(start_version, migrations):
    by_from = {}
    for migration in migrations:
        if migration.from_version in by_from:
            raise DatabaseLifecycleError(f'duplicate migration from version {migration.from_version}')
        if migration.to_version <= migration.from_version:
            raise DatabaseLifecycleError('migration versions must increase')
        by_from[migration.from_version] = migration
    pending, version = [], start_version
    while version < CURRENT_SCHEMA_VERSION:
        migration = by_from.get(version)
        if migration is None:
            raise DatabaseLifecycleError(f'no migration registered from schema version {version}')
        pending.append(migration)
        version = migration.to_version
    if version != CURRENT_SCHEMA_VERSION:
        raise DatabaseLifecycleError(f'migration chain ends at {version}, expected {CURRENT_SCHEMA_VERSION}')
    return pending


def _verify_transaction_state(conn):
    """Validate schema, foreign keys, integrity and record hashes INSIDE a transaction.

    Raises DatabaseLifecycleError on any problem so the caller can roll back
    before COMMIT.
    """
    post = classify_connection(conn)
    if post['state'] != 'current_v3':
        raise DatabaseLifecycleError('post-migration schema validation failed: ' + str(post['problems']))
    integrity, integrity_ok = _integrity_check(conn)
    if not integrity_ok:
        raise DatabaseLifecycleError('post-migration integrity_check failed: ' + integrity)
    fk = [list(r) for r in conn.execute('PRAGMA foreign_key_check')]
    if fk:
        raise DatabaseLifecycleError(f'post-migration foreign key violations: {len(fk)}')
    counts, hashes = _verify_content(conn, post['tables'])
    if hashes['mismatch_count']:
        sample = hashes['mismatches'][:5]
        raise DatabaseLifecycleError(
            f"post-migration record integrity failures: {hashes['mismatch_count']} mismatches; sample={sample}")
    return {'status': 'PASS', 'schema_state': post['state'], 'schema_version': post['user_version'],
            'integrity_check': integrity, 'foreign_key_violations': 0,
            'table_counts': counts, 'hashes': hashes}


def migrate(path, dry_run=False, backup_out=None, migrations=None):
    """Migrate a database to CURRENT_SCHEMA_VERSION.

    Dry-run and status paths are read-only. Real migrations require a verified
    pre-migration backup and run in a single transaction; failures roll back.
    """
    migrations = tuple(MIGRATIONS if migrations is None else migrations)
    p = Path(path)
    if not p.exists():
        raise DatabaseLifecycleError('database file not found: ' + str(p))
    info = _inspect_path(p)
    if not info['supported']:
        raise SchemaRefusedError(
            f"database schema state '{info['state']}' (user_version={info['user_version']}) is not supported; refusing to migrate",
            state=info['state'], user_version=info['user_version'])
    if info['state'] == 'current_v3':
        return {'status': 'OK', 'dry_run': bool(dry_run), 'changed': False, 'would_modify': False,
                'state': 'current_v3', 'schema_version': CURRENT_SCHEMA_VERSION,
                'current_schema_version': CURRENT_SCHEMA_VERSION, 'migrations': [], 'backup': None,
                'message': 'already at current schema version'}
    if info['state'] == 'blank':
        plan = [{'from_version': 0, 'to_version': CURRENT_SCHEMA_VERSION, 'name': 'initialize_schema_v3'}]
        if dry_run:
            return {'status': 'OK', 'dry_run': True, 'changed': False, 'would_modify': True,
                    'state': 'blank', 'schema_version': 0, 'current_schema_version': CURRENT_SCHEMA_VERSION,
                    'migrations': plan, 'backup': None}
        conn = sqlite3.connect(str(p), timeout=10, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA busy_timeout=5000')
            conn.execute('BEGIN IMMEDIATE')
            create_current_schema(conn)
            verification = _verify_transaction_state(conn)
            conn.execute('COMMIT')
        except Exception as exc:
            try:
                conn.execute('ROLLBACK')
            except sqlite3.Error:
                pass
            raise DatabaseLifecycleError('schema initialization failed and rolled back: ' + str(exc)) from None
        finally:
            conn.close()
        return {'status': 'OK', 'dry_run': False, 'changed': True, 'would_modify': False,
                'state': 'current_v3', 'schema_version': CURRENT_SCHEMA_VERSION,
                'current_schema_version': CURRENT_SCHEMA_VERSION, 'migrations': plan, 'backup': None,
                'verification': verification}

    pending = _pending_migrations(info['user_version'], migrations)
    plan = [{'from_version': m.from_version, 'to_version': m.to_version, 'name': m.name} for m in pending]
    if dry_run:
        return {'status': 'OK', 'dry_run': True, 'changed': False, 'would_modify': True,
                'state': info['state'], 'schema_version': info['user_version'],
                'current_schema_version': CURRENT_SCHEMA_VERSION, 'migrations': plan, 'backup': None}
    if backup_out is None:
        timestamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        backup_out = str(p.with_name(p.name + f'.backup-{timestamp}.sqlite'))
    backup_result = backup(p, backup_out)
    conn = sqlite3.connect(str(p), timeout=10, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('PRAGMA busy_timeout=5000')
        conn.execute('BEGIN IMMEDIATE')
        try:
            for migration in pending:
                migration.apply(conn)
            conn.execute(f'PRAGMA user_version = {CURRENT_SCHEMA_VERSION}')
            # Structure, FK and content verification happen before COMMIT; any
            # failure rolls back the whole migration transaction.
            verification = _verify_transaction_state(conn)
            conn.execute('COMMIT')
        except Exception as exc:
            try:
                conn.execute('ROLLBACK')
            except sqlite3.Error:
                pass
            raise DatabaseLifecycleError(
                f'migration failed and rolled back: {exc}; verified pre-migration backup: {backup_result["backup_file"]}') from None
    finally:
        conn.close()
    return {'status': 'OK', 'dry_run': False, 'changed': True, 'would_modify': False,
            'state': 'current_v3', 'schema_version': CURRENT_SCHEMA_VERSION,
            'current_schema_version': CURRENT_SCHEMA_VERSION, 'migrations': plan,
            'backup': backup_result, 'verification': verification}
