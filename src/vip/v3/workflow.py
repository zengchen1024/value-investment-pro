"""Persistent resumable research workflow state machine.

Stages: collect -> normalize -> snapshot -> historical_metrics -> NEEDS_AI ->
forecast -> valuation -> mathematical_audit -> NEEDS_REVIEW -> opportunity_risk
-> decision -> report -> archive.

Each workflow has an idempotency key; repeated identical requests reuse the same
run without duplicating logical artifacts. Stage attempts are append-only and
artifacts are content-addressed (SHA-256) so upstream changes invalidate
downstream stages while old attempts/artifacts remain auditable. AI handoff
inputs are structured assumptions/cases; AI cannot forge human review or gate
authority, and human reviews remain the separate local CLI registration.
"""
import copy
import functools
import json
import math
import os
import platform
import re
import sys
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None
try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None

from .store import (Store, ArchiveIntegrityError, need, sha, canonical, day,
                    snapshot_content_id, numeric)
from . import data as data_module
from . import providers as providers_module
from . import pipeline
from . import independent as independent_module
from .. import audit as audit_module
from .. import API_VERSION, MODEL_VERSION, PACKAGE_VERSION
from ..schema import WORKFLOW_STAGE_NAMES, WORKFLOW_STAGE_STATUSES, workflow_stage_digest
from .. import engine as model_engine
from ..engine import forecast as engine_forecast, close
from ..audit import audit_model
from ..analytics import (sensitivity, nwc_sensitivity, nwc_classification_sensitivity,
                         combined_stress)

STAGES = WORKFLOW_STAGE_NAMES
STAGE_INDEX = {name: i for i, name in enumerate(STAGES)}
STAGE_STATUSES = WORKFLOW_STAGE_STATUSES
PAUSE_STATUSES = ('NEEDS_AI', 'NEEDS_REVIEW')
SCHEMA_HANDOFF = 'vip-ai-handoff-1'
RESEARCH_WORKFLOW_VERSION = 'vip-workflow-1'
ALLOWED_REQUEST_KEYS = frozenset({
    'idempotency_key', 'symbol', 'cutoff', 'actual_period', 'case', 'assumptions',
    'allow_unreviewed', 'alternative_run_ids', 'collect', 'narrative', 'model_identifier',
    'fetch', 'refresh', 'offline', 'start', 'filing_pages', 'research_mode',
})
STAGE_DEPENDENCIES = {stage: tuple(STAGES[:i]) for i, stage in enumerate(STAGES)}
FORBIDDEN_AI_KEYS = frozenset({
    'source_status', 'economic_status', 'human_review', 'human_reviewed', 'human_attestation',
    'review_pass', 'reviewer_approved', 'approved', 'approval', 'gate_override',
    'review_status', 'reviewer_decision',
})


class WorkflowBusyError(ValueError):
    """Raised when another process/thread already holds the workflow mutation lock."""


class WorkflowLockError(ValueError):
    """Raised when the workflow lock file/backend cannot be used safely."""


_ACTIVE_LOCKS = set()
_ACTIVE_LOCKS_GUARD = threading.Lock()


@contextmanager
def exclusive(db, operation='workflow operation'):
    """Non-blocking per-database exclusive lock for workflow mutations.

    A sidecar file `<database>.workflow.lock` is locked with flock (POSIX) or
    msvcrt.locking (Windows). Concurrent start/resume/review writes for the same
    database are rejected immediately with WorkflowBusyError instead of racing.
    The lock file is intentionally not deleted (deleting lock files creates races).
    """
    db_path = getattr(db, 'path', None)
    need(db_path is not None, 'database path required for workflow lock')
    path = Path(db_path).expanduser()
    if not path.is_absolute():
        path = path.resolve()
    lock_path = Path(str(path) + '.workflow.lock')
    key = str(lock_path)
    if fcntl is None and msvcrt is None:  # pragma: no cover - platform safety
        raise WorkflowLockError(
            f'{operation} rejected: no supported OS file-locking backend (fcntl/msvcrt) is available for '
            'cross-process workflow safety')
    with _ACTIVE_LOCKS_GUARD:
        if key in _ACTIVE_LOCKS:
            raise WorkflowBusyError(
                f'{operation} rejected: another workflow operation is in progress for this database; '
                'wait for it to finish and retry')
        _ACTIVE_LOCKS.add(key)
    fd = None
    acquired_os = False
    writable = False
    busy_msg = (f'{operation} rejected: another workflow operation is in progress for this database; '
                'wait for it to finish and retry')
    try:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
            writable = True
        except OSError as exc:
            # A stale read-only lock file (e.g. mode 0444) must not block a writable DB;
            # POSIX flock works on an O_RDONLY descriptor without rewriting the file.
            if fcntl is not None:
                try:
                    fd = os.open(str(lock_path), os.O_RDONLY)
                    writable = False
                except OSError:
                    fd = None
            if fd is None:
                raise WorkflowLockError(
                    f'{operation} failed: cannot open workflow lock file {lock_path}: {exc}') from None
        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired_os = True
            except OSError:
                raise WorkflowBusyError(busy_msg) from None
        elif msvcrt is not None:  # pragma: no cover - Windows
            try:
                if os.fstat(fd).st_size == 0:
                    if not writable:
                        raise OSError('lock file is not writable')
                    os.write(fd, b'0')
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                acquired_os = True
            except OSError as exc:
                if not writable:
                    raise WorkflowLockError(
                        f'{operation} failed: cannot initialize workflow lock file {lock_path}: {exc}') from None
                raise WorkflowBusyError(busy_msg) from None
        yield
    finally:
        if fd is not None:
            try:
                if acquired_os:
                    if fcntl is not None:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                    elif msvcrt is not None:  # pragma: no cover - Windows
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass
        with _ACTIVE_LOCKS_GUARD:
            _ACTIVE_LOCKS.discard(key)


def serialized(fn):
    """Serialize public workflow mutations with a simple exclusive rejection lock."""
    @functools.wraps(fn)
    def wrapper(db, *args, **kwargs):
        with exclusive(db, fn.__name__):
            return fn(db, *args, **kwargs)
    return wrapper


def _as_bytes(value):
    if isinstance(value, bytes):
        return value
    if isinstance(value, memoryview):
        return bytes(value)
    if isinstance(value, str):
        return value.encode('utf-8', 'surrogateescape')
    return bytes(value)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def artifact_id(media_type, body):
    need(isinstance(media_type, str) and media_type.strip(), 'media_type required')
    if isinstance(body, str):
        body = body.encode('utf-8')
    need(isinstance(body, (bytes, bytearray, memoryview)), 'artifact body must be bytes or text')
    body = bytes(body)
    digest = sha(body)
    return sha(canonical({'media_type': media_type, 'sha256': digest}))


def save_artifact(db, media_type, body):
    need(getattr(db, 'schema_version', 0) >= 3, 'database schema migration required for workflow artifacts')
    need(isinstance(media_type, str) and media_type.strip(), 'media_type required')
    if isinstance(body, str):
        body = body.encode('utf-8')
    need(isinstance(body, (bytes, bytearray, memoryview)), 'artifact body must be bytes or text')
    body = bytes(body)
    digest = sha(body)
    aid = artifact_id(media_type, body)
    row = db.db.execute('SELECT media_type, sha256, body FROM artifacts WHERE id=?', (aid,)).fetchone()
    if row is not None:
        if row['media_type'] != media_type or row['sha256'] != digest or _as_bytes(row['body']) != body:
            raise ArchiveIntegrityError('artifact content conflict for ' + aid)
        return aid
    with db.db:
        db.db.execute('INSERT INTO artifacts(id,media_type,sha256,body,created) VALUES(?,?,?,?,?)',
                      (aid, media_type, digest, body, utc_now()))
    return aid


def save_json(db, obj, media_type='application/json'):
    return save_artifact(db, media_type, canonical(obj))


def load_artifact(db, aid, verify=True):
    need(getattr(db, 'schema_version', 0) >= 3, 'database schema migration required for workflow artifacts')
    need(isinstance(aid, str) and aid, 'artifact id required')
    row = db.db.execute('SELECT id, media_type, sha256, body, created FROM artifacts WHERE id=?', (aid,)).fetchone()
    if row is None:
        raise ArchiveIntegrityError('artifact missing: ' + aid)
    body = _as_bytes(row['body'])
    digest = sha(body)
    if verify:
        if digest != row['sha256']:
            raise ArchiveIntegrityError('artifact body digest mismatch: ' + aid)
        if artifact_id(row['media_type'], body) != aid:
            raise ArchiveIntegrityError('artifact content ID mismatch: ' + aid)
    return {'id': row['id'], 'media_type': row['media_type'], 'sha256': row['sha256'],
            'body': body, 'created': row['created']}


def load_artifact_json(db, aid, verify=True):
    art = load_artifact(db, aid, verify=verify)
    try:
        return json.loads(art['body'].decode('utf-8'))
    except Exception as exc:
        raise ArchiveIntegrityError('artifact JSON invalid: ' + aid + ': ' + str(exc)) from None


def _artifact_spec(media_type, payload):
    if isinstance(payload, bytes):
        return {'media_type': media_type, 'body': payload}
    if isinstance(payload, bytearray):
        return {'media_type': media_type, 'body': bytes(payload)}
    if isinstance(payload, str) and media_type != 'application/json':
        return {'media_type': media_type, 'body': payload.encode('utf-8')}
    return {'media_type': media_type, 'body': canonical(payload)}


def json_artifact(payload, media_type='application/json'):
    return _artifact_spec(media_type, payload)


def _meta(db, aid):
    art = load_artifact(db, aid, verify=True)
    return {'id': aid, 'media_type': art['media_type'], 'sha256': art['sha256']}


def _artifact_verification_error(db, aid, label=''):
    try:
        load_artifact(db, aid, verify=True)
        return None
    except Exception as exc:
        return {'artifact_id': aid, 'stage': label, 'error': str(exc)}


def verify_artifacts(db, workflow_id=None):
    """Verify artifact hashes/content IDs, workflow body digests and stage references."""
    need(getattr(db, 'schema_version', 0) >= 3, 'database schema migration required for workflow artifacts')
    errors = []
    if workflow_id is not None:
        try:
            _load_workflow(db, workflow_id)
        except Exception as exc:
            errors.append({'workflow_id': workflow_id, 'error': str(exc)})
        workflow_ids = [workflow_id]
    else:
        workflow_ids = [r['id'] for r in db.db.execute('SELECT id FROM workflows ORDER BY created,id')]
    seen = set()
    checked = 0
    for wid in workflow_ids:
        try:
            wf = _load_workflow(db, wid)
        except Exception as exc:
            errors.append({'workflow_id': wid, 'error': str(exc)})
            continue
        referenced = []
        if wf.get('handoff_artifact_id'):
            referenced.append(wf['handoff_artifact_id'])
        try:
            stage_rows = _stage_rows(db, wid)
        except Exception as exc:
            errors.append({'workflow_id': wid, 'error': 'stage records corrupt: ' + str(exc)})
            stage_rows = []
        for row in stage_rows:
            for aid in list(row['input_artifacts']) + list(row['output_artifacts']):
                if isinstance(aid, str) and aid:
                    referenced.append(aid)
                else:
                    errors.append({'workflow_id': wid, 'stage': row['stage'], 'error': 'artifact reference must be string'})
        for aid in referenced:
            if aid in seen:
                continue
            seen.add(aid)
            checked += 1
            err = _artifact_verification_error(db, aid)
            if err:
                err['workflow_id'] = wid
                errors.append(err)
    # Also verify unreferenced artifact rows so tampering cannot hide in storage.
    if workflow_id is None:
        for row in db.db.execute('SELECT id FROM artifacts ORDER BY id'):
            if row['id'] in seen:
                continue
            seen.add(row['id'])
            checked += 1
            err = _artifact_verification_error(db, row['id'])
            if err:
                errors.append(err)
    return {'ok': not errors, 'workflow_id': workflow_id, 'workflows_checked': len(workflow_ids),
            'artifacts_checked': checked, 'errors': errors}


def _normalize_request(request):
    need(isinstance(request, dict), 'request must be an object')
    extra = [k for k in request if k not in ALLOWED_REQUEST_KEYS]
    need(not extra, 'unexpected request keys: ' + str(sorted(extra)))
    key = request.get('idempotency_key')
    need(isinstance(key, str) and key.strip() and len(key.strip()) <= 200, 'idempotency_key required (non-empty string <=200)')
    req = copy.deepcopy(request)
    req['idempotency_key'] = key.strip()
    need('symbol' in req, 'symbol required')
    req['symbol'] = providers_module.symbol_ok(req['symbol'])
    need('cutoff' in req, 'cutoff required')
    req['cutoff'] = day(req['cutoff'])
    if req.get('actual_period') is not None:
        req['actual_period'] = day(req['actual_period'])
        need(req['actual_period'] <= req['cutoff'], 'actual_period must not be after cutoff')
    need(not ('case' in req and 'assumptions' in req), 'request cannot contain both case and assumptions')
    if 'case' in req:
        need(isinstance(req['case'], dict), 'request.case must be an object')
    if 'assumptions' in req:
        need(isinstance(req['assumptions'], dict), 'request.assumptions must be an object')
    if 'allow_unreviewed' in req:
        need(type(req['allow_unreviewed']) is bool, 'allow_unreviewed must be boolean')
    if 'alternative_run_ids' in req:
        ids = req['alternative_run_ids']
        need(isinstance(ids, list) and len(ids) <= 30 and all(isinstance(x, str) and x for x in ids),
             'alternative_run_ids must be a list of strings')
    if 'collect' in req:
        need(isinstance(req['collect'], dict), 'request.collect must be an object')
    if 'narrative' in req:
        need(isinstance(req['narrative'], dict), 'request.narrative must be an object')
    if 'model_identifier' in req:
        need(isinstance(req['model_identifier'], str) and req['model_identifier'].strip()
             and len(req['model_identifier'].strip()) <= 200, 'model_identifier must be a non-empty string <=200')
        req['model_identifier'] = req['model_identifier'].strip()
    if 'research_mode' in req:
        need(isinstance(req['research_mode'], str) and req['research_mode'].strip(), 'research_mode must be a string')
        mode = pipeline.RESEARCH_MODE_ALIASES.get(req['research_mode'].strip())
        need(mode is not None, 'research_mode must be ordinary_research/deep_research/formal_action_review')
        req['research_mode'] = mode
        if mode == 'formal_action_review' and req.get('allow_unreviewed') is True:
            raise ValueError('formal_action_review cannot use allow_unreviewed; separate human review is required')
    return req


def _runtime_info(request):
    def v(mod, attr):
        try:
            value = getattr(mod, attr)
            return value if isinstance(value, (str, int, float, bool)) or value is None else str(value)
        except Exception:
            return 'unknown'
    return {
        'package_version': PACKAGE_VERSION, 'api_version': API_VERSION, 'model_version': MODEL_VERSION,
        'model_formula_version': v(model_engine, 'MODEL_FORMULA_VERSION'),
        'policy_versions': {
            'nwc': v(model_engine, 'NWC_MAPPING_VERSION'), 'cash': v(model_engine, 'CASH_POLICY_VERSION'),
            'buyback': v(model_engine, 'BUYBACK_POLICY_VERSION'),
            'valuation': v(model_engine, 'VALUATION_POLICY_VERSION'),
            'financing': v(model_engine, 'FINANCING_POLICY_VERSION'),
        },
        'audit_versions': {
            'decimal_reconstruction': v(independent_module, 'MODEL_FORMULA_VERSION'),
            'arithmetic_reconciliation': v(audit_module, 'FORMULA_VERSION'),
        },
        'data_versions': {
            'mapping': v(providers_module, 'MAPPING_VERSION'),
            'selection_policy': v(data_module, 'SELECTION_POLICY_VERSION'),
            'metrics': v(data_module, 'METRICS_VERSION'), 'p2_fields': v(data_module, 'P2_FIELDS_VERSION'),
        },
        'strategy_versions': {'research_workflow': RESEARCH_WORKFLOW_VERSION, 'report': 'vip-report-2'},
        'runtime_environment': {
            'python_version': platform.python_version(),
            'python_implementation': platform.python_implementation(),
            'platform_system': platform.system(),
            'platform_machine': platform.machine(),
        },
        'actual_model_identifier': request.get('model_identifier') or 'unknown',
        'actual_model_identifier_note': ('declared by request' if request.get('model_identifier')
                                         else 'unknown: request did not supply model_identifier'),
    }


def _stage_versions(stage):
    base = {'package_version': PACKAGE_VERSION, 'api_version': API_VERSION}
    if stage == 'collect':
        base['providers_mapping'] = getattr(providers_module, 'MAPPING_VERSION', 'unknown')
    elif stage in ('normalize', 'snapshot'):
        base['selection_policy'] = getattr(data_module, 'SELECTION_POLICY_VERSION', 'unknown')
        base['providers_mapping'] = getattr(providers_module, 'MAPPING_VERSION', 'unknown')
    elif stage == 'historical_metrics':
        base['metrics'] = getattr(data_module, 'METRICS_VERSION', 'unknown')
        base['p2_fields'] = getattr(data_module, 'P2_FIELDS_VERSION', 'unknown')
        base['selection_policy'] = getattr(data_module, 'SELECTION_POLICY_VERSION', 'unknown')
    elif stage in ('NEEDS_AI', 'forecast', 'valuation'):
        base['model_formula'] = getattr(model_engine, 'MODEL_FORMULA_VERSION', 'unknown')
        base['policies'] = {
            'nwc': getattr(model_engine, 'NWC_MAPPING_VERSION', 'unknown'),
            'cash': getattr(model_engine, 'CASH_POLICY_VERSION', 'unknown'),
            'buyback': getattr(model_engine, 'BUYBACK_POLICY_VERSION', 'unknown'),
            'valuation': getattr(model_engine, 'VALUATION_POLICY_VERSION', 'unknown'),
            'financing': getattr(model_engine, 'FINANCING_POLICY_VERSION', 'unknown'),
        }
        if stage == 'valuation':
            base['analytics'] = 'vip-analytics-1'
        if stage == 'NEEDS_AI':
            base['build_case'] = 'vip-build-case-1'
    elif stage == 'mathematical_audit':
        base['decimal_reconstruction'] = getattr(independent_module, 'MODEL_FORMULA_VERSION', 'unknown')
        base['arithmetic_reconciliation'] = getattr(audit_module, 'FORMULA_VERSION', 'unknown')
    else:
        base.update({
            'model_formula': getattr(model_engine, 'MODEL_FORMULA_VERSION', 'unknown'),
            'policies': {
                'nwc': getattr(model_engine, 'NWC_MAPPING_VERSION', 'unknown'),
                'cash': getattr(model_engine, 'CASH_POLICY_VERSION', 'unknown'),
                'buyback': getattr(model_engine, 'BUYBACK_POLICY_VERSION', 'unknown'),
                'valuation': getattr(model_engine, 'VALUATION_POLICY_VERSION', 'unknown'),
                'financing': getattr(model_engine, 'FINANCING_POLICY_VERSION', 'unknown'),
            },
            'decimal_reconstruction': getattr(independent_module, 'MODEL_FORMULA_VERSION', 'unknown'),
            'arithmetic_reconciliation': getattr(audit_module, 'FORMULA_VERSION', 'unknown'),
            'data_versions': {
                'mapping': getattr(providers_module, 'MAPPING_VERSION', 'unknown'),
                'selection_policy': getattr(data_module, 'SELECTION_POLICY_VERSION', 'unknown'),
                'metrics': getattr(data_module, 'METRICS_VERSION', 'unknown'),
                'p2_fields': getattr(data_module, 'P2_FIELDS_VERSION', 'unknown'),
            },
            'strategy': {'research_workflow': RESEARCH_WORKFLOW_VERSION, 'report': 'vip-report-2'},
            'actual_model_identifier': 'included-in-runtime',
        })
    return base


def workflow_id_for(request_or_fields):
    if isinstance(request_or_fields, dict) and 'idempotency_key' in request_or_fields:
        key = request_or_fields['idempotency_key']
        symbol = providers_module.symbol_ok(request_or_fields['symbol'])
        cutoff = day(request_or_fields['cutoff'])
    else:
        key = request_or_fields['idempotency_key']
        symbol = request_or_fields['symbol']
        cutoff = request_or_fields['cutoff']
    return sha(canonical({'idempotency_key': key, 'symbol': symbol, 'cutoff': cutoff}))


def _make_handoff_artifact(db, request):
    if 'case' in request and request['case'] is not None:
        payload = {'schema': SCHEMA_HANDOFF, 'kind': 'case', 'role': 'ai_analyst',
                   'not_human_review': True, 'warning': 'AI handoff is not human review or source certification.',
                   'payload': request['case']}
        return save_json(db, payload)
    if 'assumptions' in request and request['assumptions'] is not None:
        payload = {'schema': SCHEMA_HANDOFF, 'kind': 'assumptions', 'role': 'ai_analyst',
                   'not_human_review': True, 'warning': 'AI handoff is not human review or source certification.',
                   'payload': request['assumptions']}
        return save_json(db, payload)
    return None


def _load_workflow(db, workflow_id, verify=True):
    need(getattr(db, 'schema_version', 0) >= 3, 'database schema migration required for workflow persistence')
    row = db.db.execute('SELECT * FROM workflows WHERE id=?', (workflow_id,)).fetchone()
    if row is None:
        raise ValueError('workflow not found: ' + str(workflow_id))
    body = _as_bytes(row['body'])
    if verify and sha(body) != row['digest']:
        raise ArchiveIntegrityError('workflow body digest mismatch: ' + str(workflow_id))
    try:
        wf = json.loads(body.decode('utf-8'))
    except Exception as exc:
        raise ArchiveIntegrityError('workflow body invalid JSON: ' + str(workflow_id)) from None
    if not isinstance(wf, dict) or wf.get('workflow_id') != row['id']:
        raise ArchiveIntegrityError('workflow identity mismatch: ' + str(workflow_id))
    if (wf.get('idempotency_key') != row['idempotency_key'] or wf.get('symbol') != row['symbol']
            or wf.get('cutoff') != row['cutoff'] or wf.get('request_digest') != row['request_digest']
            or wf.get('status') != row['status']):
        raise ArchiveIntegrityError('workflow header/body mismatch: ' + str(workflow_id))
    return wf


def _save_workflow(db, wf):
    wf = copy.deepcopy(wf)
    wf['updated'] = utc_now()
    body = canonical(wf)
    digest = sha(body)
    with db.db:
        db.db.execute('UPDATE workflows SET request_digest=?, status=?, body=?, digest=?, updated=? WHERE id=?',
                      (wf['request_digest'], wf['status'], body, digest, wf['updated'], wf['workflow_id']))
    return wf


def _stage_rows(db, workflow_id):
    out = []
    for r in db.db.execute('SELECT * FROM workflow_stages WHERE workflow_id=? ORDER BY stage, attempt', (workflow_id,)):
        try:
            ins = json.loads(r['input_artifacts']); outs = json.loads(r['output_artifacts']); log = json.loads(r['log'])
            attempt = int(r['attempt'])
        except Exception:
            raise ArchiveIntegrityError('workflow stage record malformed: ' + str(workflow_id)) from None
        if not isinstance(ins, list) or not isinstance(outs, list) or not isinstance(log, list):
            raise ArchiveIntegrityError('workflow stage record malformed: ' + str(workflow_id))
        expected = workflow_stage_digest(r['workflow_id'], r['stage'], attempt, r['status'], r['input_digest'],
                                         ins, outs, log, r['error'], r['started'], r['finished'])
        if r['digest'] != expected:
            raise ArchiveIntegrityError('workflow stage row digest mismatch: ' + str(workflow_id) + '/' + str(r['stage']) + '/' + str(r['attempt']))
        if r['stage'] not in STAGE_INDEX or r['status'] not in STAGE_STATUSES or attempt < 1:
            raise ArchiveIntegrityError('workflow stage record invalid enum/attempt: ' + str(workflow_id))
        if r['status'] == 'SKIPPED' and r['stage'] != 'NEEDS_REVIEW':
            raise ArchiveIntegrityError('workflow stage SKIPPED not allowed for ' + str(r['stage']))
        out.append({'workflow_id': r['workflow_id'], 'stage': r['stage'], 'attempt': attempt,
                    'status': r['status'], 'input_digest': r['input_digest'], 'input_artifacts': ins,
                    'output_artifacts': outs, 'log': log, 'error': r['error'],
                    'started': r['started'], 'finished': r['finished'], 'digest': r['digest']})
    return out


def _latest_stages(db, workflow_id):
    latest = {}
    counts = {}
    for row in _stage_rows(db, workflow_id):
        counts[row['stage']] = counts.get(row['stage'], 0) + 1
        if row['stage'] not in latest or row['attempt'] > latest[row['stage']]['attempt']:
            latest[row['stage']] = row
    return latest, counts


def _insert_stage(db, workflow_id, stage, attempt, status, input_digest, input_ids, output_ids, log, error, started, finished=None):
    input_ids = list(input_ids); output_ids = list(output_ids); log = list(log)
    digest = workflow_stage_digest(workflow_id, stage, attempt, status, input_digest, input_ids,
                                   output_ids, log, error, started, finished)
    with db.db:
        db.db.execute('INSERT INTO workflow_stages(workflow_id,stage,attempt,status,input_digest,input_artifacts,'
                      'output_artifacts,log,error,started,finished,digest) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                      (workflow_id, stage, attempt, status, input_digest, canonical(input_ids),
                       canonical(output_ids), canonical(log), error, started, finished, digest))


def _finish_stage(db, workflow_id, stage, attempt, status, output_ids, log, error=None):
    row = db.db.execute('SELECT * FROM workflow_stages WHERE workflow_id=? AND stage=? AND attempt=?',
                        (workflow_id, stage, attempt)).fetchone()
    need(row is not None, 'stage attempt missing: ' + stage + '/' + str(attempt))
    try:
        input_ids = json.loads(row['input_artifacts'])
    except Exception:
        input_ids = []
    output_ids = list(output_ids); log = list(log)
    finished = utc_now()
    digest = workflow_stage_digest(workflow_id, stage, attempt, status, row['input_digest'], input_ids,
                                   output_ids, log, error, row['started'], finished)
    with db.db:
        db.db.execute('UPDATE workflow_stages SET status=?, output_artifacts=?, log=?, error=?, finished=?, digest=? '
                      'WHERE workflow_id=? AND stage=? AND attempt=?',
                      (status, canonical(output_ids), canonical(log), error, finished, digest,
                       workflow_id, stage, attempt))


def _stage_request_slice(stage, wf):
    req = wf['request']
    if stage in ('collect', 'normalize', 'snapshot', 'historical_metrics'):
        core = {k: req.get(k) for k in ('symbol', 'cutoff', 'actual_period', 'fetch', 'refresh', 'offline',
                                        'start', 'collect', 'filing_pages')}
    elif stage == 'NEEDS_AI':
        core = {'symbol': req.get('symbol'), 'cutoff': req.get('cutoff'), 'actual_period': req.get('actual_period'),
                'handoff_artifact_id': wf.get('handoff_artifact_id')}
    elif stage in ('forecast', 'valuation', 'mathematical_audit'):
        core = {'symbol': req.get('symbol'), 'cutoff': req.get('cutoff'),
                'actual_period': req.get('actual_period'), 'handoff_artifact_id': wf.get('handoff_artifact_id')}
    elif stage == 'NEEDS_REVIEW':
        core = {'allow_unreviewed': bool(req.get('allow_unreviewed', False)),
                'research_mode': _research_mode(req),
                'symbol': req.get('symbol'), 'cutoff': req.get('cutoff')}
    elif stage == 'opportunity_risk':
        core = {'alternative_run_ids': req.get('alternative_run_ids', []),
                'allow_unreviewed': bool(req.get('allow_unreviewed', False)),
                'symbol': req.get('symbol'), 'cutoff': req.get('cutoff')}
    elif stage == 'decision':
        core = {'alternative_run_ids': req.get('alternative_run_ids', []),
                'allow_unreviewed': bool(req.get('allow_unreviewed', False)),
                'symbol': req.get('symbol'), 'cutoff': req.get('cutoff'),
                'adversarial_digest': sha(canonical({'reviews': wf.get('adversarial_reviews') or [],
                                                     'responses': wf.get('adversarial_responses') or []}))}
    elif stage == 'report':
        core = {'alternative_run_ids': req.get('alternative_run_ids', []),
                'allow_unreviewed': bool(req.get('allow_unreviewed', False)),
                'narrative': req.get('narrative'),
                'adversarial_digest': sha(canonical({'reviews': wf.get('adversarial_reviews') or [],
                                                     'responses': wf.get('adversarial_responses') or []}))}
    elif stage == 'archive':
        core = {'request_digest': wf.get('request_digest'),
                'alternative_run_ids': req.get('alternative_run_ids', []),
                'allow_unreviewed': bool(req.get('allow_unreviewed', False)),
                'symbol': req.get('symbol'), 'cutoff': req.get('cutoff')}
    else:
        core = {'symbol': req.get('symbol'), 'cutoff': req.get('cutoff')}
    return sha(canonical(core))


def _external_review_digest(db, wf, latest):
    case_rows = latest.get('NEEDS_AI')
    need(case_rows and case_rows['output_artifacts'], 'case artifact missing for review binding')
    case = load_artifact_json(db, case_rows['output_artifacts'][0], verify=True)
    snapshot_id = wf.get('snapshot_id')
    if snapshot_id is None:
        snap_row = latest.get('snapshot')
        need(snap_row and snap_row['output_artifacts'], 'snapshot artifact missing for review binding')
        snapshot_id = load_artifact_json(db, snap_row['output_artifacts'][0], verify=True).get('snapshot_id')
    bundle = pipeline.materialize(db, case, snapshot_id=snapshot_id)
    review, state = pipeline._review_lookup(db, case, bundle)
    return sha(canonical({'state': state, 'review': review}))


def _expected_input(db, wf, stage, latest, tolerant=False):
    inputs = []
    for dep in STAGE_DEPENDENCIES[stage]:
        row = latest.get(dep)
        if row:
            inputs.extend(row['output_artifacts'])
    if stage == 'NEEDS_AI' and wf.get('handoff_artifact_id'):
        inputs.append(wf['handoff_artifact_id'])
    # Deduplicate preserving order.
    inputs = list(dict.fromkeys(inputs))
    metas = []
    for aid in inputs:
        try:
            metas.append(_meta(db, aid))
        except Exception as exc:
            if not tolerant:
                raise
            metas.append({'id': aid, 'sha256': 'UNVERIFIABLE', 'error': str(exc)})
    external = None
    if stage == 'NEEDS_REVIEW':
        try:
            external = _external_review_digest(db, wf, latest)
        except Exception as exc:
            if not tolerant:
                raise
            external = 'UNVERIFIABLE:' + str(exc)
    payload = {'stage': stage, 'request_slice': _stage_request_slice(stage, wf),
               'versions': _stage_versions(stage),
               'model_identifier': wf['request'].get('model_identifier') or 'unknown',
               'external_review_digest': external, 'inputs': metas}
    return sha(canonical(payload)), inputs


def _verify_outputs(db, row, tolerate=False):
    for aid in list(row.get('output_artifacts') or []) + list(row.get('input_artifacts') or []):
        if not isinstance(aid, str) or not aid:
            return False
        try:
            load_artifact(db, aid, verify=True)
        except Exception:
            if tolerate:
                return False
            raise
    return True


def _case_artifact(ctx):
    ids = ctx['latest_outputs'].get('NEEDS_AI') or []
    need(ids, 'case artifact missing from NEEDS_AI stage')
    return ids[0], load_artifact_json(ctx['db'], ids[0])


def _check_forbidden_ai_keys(obj, path='handoff'):
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() in FORBIDDEN_AI_KEYS:
                found.append((path + '.' + k))
            found.extend(_check_forbidden_ai_keys(v, path + '.' + str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            found.extend(_check_forbidden_ai_keys(v, path + f'[{i}]'))
    return found


def _validate_case_handoff(case, symbol, cutoff, actual_period, warnings):
    need(isinstance(case, dict), 'case handoff must be an object')
    bad = _check_forbidden_ai_keys(case)
    need(not bad, 'AI handoff cannot set gate/human review authority: ' + ', '.join(bad[:5]))
    cleaned = copy.deepcopy(case)
    if cleaned.get('symbol') is None:
        cleaned['symbol'] = symbol
    need(cleaned.get('symbol') == symbol, 'case.symbol does not match workflow symbol')
    if cleaned.get('as_of') is None:
        cleaned['as_of'] = cutoff
    need(cleaned.get('as_of') == cutoff, 'case.as_of does not match workflow cutoff')
    if actual_period is not None:
        if cleaned.get('actual_period') is None:
            cleaned['actual_period'] = actual_period
        need(cleaned.get('actual_period') == actual_period, 'case.actual_period does not match workflow actual_period')
    # Legacy ignored gate-like fields are never trusted. False/UNKNOWN placeholders are stripped;
    # attempts to set approval or user risk policy are rejected.
    if cleaned.get('primary_sources_reviewed') not in (None, False):
        raise ValueError('AI handoff cannot claim primary_sources_reviewed')
    if isinstance(cleaned.get('audit'), dict):
        if cleaned['audit'].get('reviewed') not in (None, False):
            raise ValueError('AI handoff cannot claim audit.reviewed')
    if isinstance(cleaned.get('judgments'), dict):
        for k, v in cleaned['judgments'].items():
            st = v.get('status') if isinstance(v, dict) else v
            if st not in (None, 'UNKNOWN'):
                raise ValueError('AI handoff cannot supply review judgments')
    rp = cleaned.get('risk_policy')
    if rp is not None:
        if not isinstance(rp, dict):
            raise ValueError('AI handoff cannot supply user risk policy')
        if rp.get('user_confirmed') is True or any(rp.get(k) is not None for k in
                ('weight', 'loss_budget', 'stress_decline', 'proposed_weight')):
            raise ValueError('AI handoff cannot supply user-confirmed risk policy; human review remains separate')
    alts = cleaned.get('alternatives')
    if isinstance(alts, list):
        if any(isinstance(a, dict) and a.get('verified') is True for a in alts):
            raise ValueError('AI handoff cannot supply verified alternatives')
    stripped = []
    for key in ('primary_sources_reviewed', 'audit', 'judgments', 'risk_policy', 'alternatives',
                'actual', 'facts', 'evidence'):
        if key in cleaned:
            cleaned.pop(key)
            stripped.append(key)
    if stripped:
        warnings.append('ignored legacy AI-provided fields removed from workflow case artifact: ' + ','.join(stripped))
    return cleaned


def _validate_assumptions_handoff(payload, symbol, cutoff, actual_period, warnings):
    need(isinstance(payload, dict), 'assumptions handoff must be an object')
    bad = _check_forbidden_ai_keys(payload)
    need(not bad, 'AI handoff cannot set gate/human review authority: ' + ', '.join(bad[:5]))
    wrapper = payload
    is_wrapper = (payload.get('schema') in ('vip-ai-assumptions-1', 'vip-ai-handoff-1') and 'assumptions' in payload) or \
                 (isinstance(payload.get('assumptions'), dict) and 'model' not in payload and 'scenarios' not in payload)
    if is_wrapper:
        spec = payload['assumptions']
        allowed_wrapper = {'schema', 'assumptions', 'research_questions', 'unknowns', 'qualitative',
                           'business_analysis', 'industry_analysis', 'capital_allocation', 'counterarguments',
                           'monitoring', 'key_evidence', 'narrative', 'not_human_review', 'role'}
        extra = [k for k in payload if k not in allowed_wrapper]
        need(not extra, 'unexpected assumptions wrapper keys: ' + str(sorted(extra)))
        if payload.get('role') not in (None, 'ai_analyst', 'ai_researcher'):
            need(payload.get('role') != 'human' and payload.get('role') != 'human_reviewer',
                 'AI handoff cannot claim human reviewer role')
    else:
        spec = payload
    need(isinstance(spec, dict), 'structured assumptions spec must be an object')
    spec = copy.deepcopy(spec)
    if spec.get('symbol') is None:
        spec['symbol'] = symbol
    need(spec.get('symbol') == symbol, 'assumptions.symbol does not match workflow symbol')
    if spec.get('as_of') is None:
        spec['as_of'] = cutoff
    need(spec.get('as_of') == cutoff, 'assumptions.as_of does not match workflow cutoff')
    if actual_period is not None:
        if spec.get('actual_period') is None:
            spec['actual_period'] = actual_period
        need(spec.get('actual_period') == actual_period, 'assumptions.actual_period does not match workflow actual_period')
    rq = wrapper.get('research_questions', spec.get('research_questions'))
    if rq is not None:
        need(isinstance(rq, list) and len(rq) <= 30, 'research_questions must be a bounded list')
        for i, item in enumerate(rq):
            if isinstance(item, str):
                need(item.strip(), f'research_questions[{i}] must be non-empty')
            else:
                need(isinstance(item, dict), f'research_questions[{i}] must be string or object')
                need(isinstance(item.get('question'), str) and item['question'].strip(),
                     f'research_questions[{i}].question required')
                need('score' not in item and 'numeric_score' not in item,
                     'research questions must not be mechanically scored')
                if 'evidence_ids' in item:
                    need(isinstance(item['evidence_ids'], list) and all(isinstance(x, str) and x for x in item['evidence_ids']),
                         f'research_questions[{i}].evidence_ids must be strings')
                if 'status' in item:
                    need(item['status'] in ('UNKNOWN', 'OPEN', 'SUPPORTED', 'CHALLENGED', 'INSUFFICIENT'),
                         f'research_questions[{i}].status invalid')
    metadata_fields = {}
    for key in ('research_questions', 'unknowns', 'qualitative', 'business_analysis', 'industry_analysis',
                'capital_allocation', 'counterarguments', 'monitoring', 'key_evidence', 'narrative'):
        if key in wrapper:
            metadata_fields[key] = copy.deepcopy(wrapper[key])
        elif key in spec and key not in ('model', 'scenarios'):
            metadata_fields[key] = copy.deepcopy(spec[key])
    if 'scenarios' in spec and isinstance(spec['scenarios'], dict):
        for sname in ('bear', 'base', 'bull', 'stress'):
            need(sname in spec['scenarios'], 'assumptions.scenarios missing ' + sname)
    return spec, metadata_fields


def _stage_collect(ctx):
    db, req = ctx['db'], ctx['request']
    symbol, cutoff = ctx['symbol'], ctx['cutoff']
    cfg = dict(req.get('collect') or {})
    do_fetch = bool(cfg.get('fetch', req.get('fetch', False)))
    if 'offline' in cfg or 'offline' in req:
        do_fetch = do_fetch and not bool(cfg.get('offline', req.get('offline', False)))
    if not do_fetch:
        raw_count = int(db.db.execute('SELECT COUNT(*) FROM raw WHERE symbol=?', (symbol,)).fetchone()[0])
        facts = db.facts(symbol, cutoff)
        payload = {'stage': 'collect', 'mode': 'archived', 'symbol': symbol, 'cutoff': cutoff,
                   'fetched': False, 'raw_count': raw_count, 'facts_count': len(facts),
                   'warning': 'No network fetch requested; workflow uses archived raw/facts only. Missing values remain UNKNOWN.'}
        return {'status': 'PASSED', 'artifacts': [json_artifact(payload)],
                'log': [f'archived mode: {raw_count} raw snapshots, {len(facts)} facts <= cutoff']}
    start = cfg.get('start', req.get('start', '2010-01-01'))
    start = day(start)
    need(start <= cutoff, 'collect start must not be after cutoff')
    filing_pages = cfg.get('filing_pages', req.get('filing_pages', 5))
    need(type(filing_pages) is int and 1 <= filing_pages <= 30, 'filing_pages must be 1..30')
    refresh = bool(cfg.get('refresh', req.get('refresh', False)))
    offline = bool(cfg.get('offline', req.get('offline', False)))
    need(not (refresh and offline), 'refresh and offline are mutually exclusive')
    jobs = {}
    for kind in providers_module.MAP:
        jobs[kind] = (lambda kind=kind: providers_module.financials(
            db, symbol, kind, cutoff, start, refresh=refresh, offline=offline))
    jobs['recent_prices'] = (lambda: providers_module.prices(
        db, symbol, str(max(date.fromisoformat(start), date.fromisoformat(cutoff) - timedelta(days=21))),
        cutoff, refresh=refresh, offline=offline))
    jobs['filing_index'] = (lambda: providers_module.filings(
        db, symbol, start, cutoff, filing_pages, refresh=refresh, offline=offline))
    steps = {}
    network_anomalies = []
    errors = []
    for name, fn in jobs.items():
        try:
            res = fn()
            step = {'status': 'FETCHED', 'result': res}
            if isinstance(res, dict) and res.get('fallback_used'):
                step['status'] = 'DEGRADED'
                network_anomalies.append({'step': name, 'primary_source': res.get('primary_source'),
                                          'sources': res.get('sources')})
            steps[name] = step
        except Exception as exc:
            steps[name] = {'status': 'ERROR', 'reason': str(exc)}
            errors.append(name + ': ' + str(exc))
    succeeded = [k for k, v in steps.items() if v['status'] in ('FETCHED', 'DEGRADED')]
    if not succeeded:
        raise ValueError('collection failed: all provider steps failed: ' + '; '.join(errors))
    degraded = any(v['status'] == 'DEGRADED' for v in steps.values())
    partial = bool(errors) or degraded or any(
        isinstance(v.get('result'), dict) and v['result'].get('complete_pages') is False for v in steps.values())
    payload = {'stage': 'collect', 'mode': 'network' if not offline else 'offline_provider',
               'symbol': symbol, 'cutoff': cutoff, 'fetched': not offline, 'steps': steps,
               'status': 'PARTIAL' if partial else 'FETCHED', 'errors': errors,
               'network_anomalies': network_anomalies,
               'data_mode': 'offline' if offline else ('refresh' if refresh else 'cache_or_network'),
               'warning': 'FETCHED/PARTIAL is not verified; archive bytes and missing values remain explicit.'}
    log = [f'network collection: {len(succeeded)}/{len(steps)} steps returned data',
           f'status={payload["status"]}']
    if errors:
        log.append('collection errors: ' + '; '.join(errors))
    return {'status': 'PASSED', 'artifacts': [json_artifact(payload)], 'log': log,
            'warnings': errors + ([ 'primary source fallback used: ' + json.dumps(network_anomalies, ensure_ascii=False)] if network_anomalies else [])}


def _stage_normalize(ctx):
    db, symbol, cutoff = ctx['db'], ctx['symbol'], ctx['cutoff']
    snap = data_module.snapshot(db, symbol, cutoff, persist=False)
    payload = {'stage': 'normalize', 'symbol': symbol, 'cutoff': cutoff,
               'snapshot_id': snap['snapshot_id'], 'selection_policy_version': snap['selection_policy_version'],
               'facts_count': len(snap['facts']), 'conflicts': snap['conflicts'],
               'revisions': snap['revisions'], 'provenance': snap.get('provenance'),
               'source_authenticity': snap.get('source_authenticity'),
               'point_in_time': snap.get('point_in_time'),
               'warning': 'Byte reparse/hash normalization only; provider truth and accounting semantics not certified.'}
    return {'status': 'PASSED', 'artifacts': [json_artifact(payload)],
            'log': [f"normalized {len(snap['facts'])} facts; conflicts={len(snap['conflicts'])} revisions={len(snap['revisions'])}"]}


def _stage_snapshot(ctx):
    db, symbol, cutoff = ctx['db'], ctx['symbol'], ctx['cutoff']
    snap = data_module.snapshot(db, symbol, cutoff, persist=True)
    need(snap.get('persisted') is True, 'snapshot was not persisted')
    need(snapshot_content_id(snap) == snap['snapshot_id'], 'snapshot content ID mismatch')
    # Verify the persisted snapshot can be reloaded exactly (frozen research snapshot).
    reloaded = db.load_snapshot(snap['snapshot_id'])
    need(reloaded.get('snapshot_id') == snap['snapshot_id'], 'persisted snapshot reload mismatch')
    return {'status': 'PASSED', 'artifacts': [json_artifact(snap)],
            'log': [f"persisted frozen snapshot {snap['snapshot_id']} ({len(snap['facts'])} facts)"],
            'metadata': {'snapshot_id': snap['snapshot_id']}}


def _stage_historical_metrics(ctx):
    ids = ctx['latest_outputs'].get('snapshot') or []
    need(ids, 'snapshot artifact missing')
    snap = load_artifact_json(ctx['db'], ids[0])
    need(snap.get('snapshot_id') == ctx.get('snapshot_id'), 'workflow snapshot_id mismatch')
    need(snapshot_content_id(snap) == snap['snapshot_id'], 'frozen snapshot content ID mismatch')
    m = data_module.metrics(snap)
    payload = {'stage': 'historical_metrics', 'snapshot_id': snap['snapshot_id'],
               'metrics': m, 'formula_version': m.get('formula_version'),
               'warning': 'Historical metrics derived from frozen snapshot; missing values remain missing.'}
    log = [f"computed historical metrics for {len(m.get('periods', []))} periods"]
    return {'status': 'PASSED', 'artifacts': [json_artifact(payload)], 'log': log}


def _stage_needs_ai(ctx):
    db = ctx['db']
    handoff_id = ctx.get('handoff_artifact_id')
    if not handoff_id:
        payload = {'stage': 'NEEDS_AI', 'status': 'NEEDS_AI',
                   'required': 'Submit structured AI assumptions or a case; include variables, paths/ranges, evidence_ids, rationale, counterarguments, falsification_conditions.',
                   'not_human_review': True}
        return {'status': 'NEEDS_AI', 'artifacts': [json_artifact(payload)],
                'log': ['NEEDS_AI: structured handoff required before forecast']}
    handoff = load_artifact_json(db, handoff_id)
    need(isinstance(handoff, dict) and handoff.get('not_human_review') is True,
         'AI handoff must explicitly declare not_human_review')
    role = handoff.get('role')
    need(role not in ('human', 'human_reviewer', 'reviewer_human'),
         'AI handoff cannot claim human reviewer role')
    kind = handoff.get('kind')
    payload = handoff.get('payload')
    need(kind in ('case', 'assumptions'), 'handoff kind must be case or assumptions')
    warnings = []
    snapshot_id = ctx.get('snapshot_id')
    if snapshot_id is None:
        ids = ctx['latest_outputs'].get('snapshot') or []
        need(ids, 'snapshot artifact missing')
        snapshot_id = load_artifact_json(db, ids[0]).get('snapshot_id')
    need(snapshot_id, 'snapshot_id missing for NEEDS_AI handoff')
    if kind == 'case':
        case = _validate_case_handoff(payload, ctx['symbol'], ctx['cutoff'],
                                      ctx['request'].get('actual_period'), warnings)
        warnings.append('legacy/non-canonical full-case handoff: structured assumptions handoff is the canonical contract that enforces complete provenance/falsification; full-case fields are not strictly validated here')
        meta_payload = {'stage': 'NEEDS_AI', 'kind': 'case', 'canonical_structured_handoff': False,
                        'not_human_review': True, 'snapshot_id': snapshot_id,
                        'warnings': warnings, 'metadata': {}, 'case_sha256': sha(canonical(case))}
        log = ['validated AI case handoff (legacy/non-canonical); ignored gate authority fields stripped']
    else:
        spec, metadata_fields = _validate_assumptions_handoff(
            payload, ctx['symbol'], ctx['cutoff'], ctx['request'].get('actual_period'), warnings)
        from ..build_case import build as build_case
        case, info = build_case(spec, db, snapshot_id=snapshot_id)
        warnings.extend(info.get('warnings') or [])
        # Mandatory structured assumption contract: falsification conditions, baseline and
        # forecast provenance (variables, paths/ranges, evidence IDs, rationale, counterarguments,
        # falsification conditions) must be complete for a structured AI handoff.
        need(bool(pipeline.validate_falsification_conditions(case.get('falsification_conditions'))),
             'structured AI assumptions require non-empty falsification_conditions')
        bundle = pipeline.materialize(db, case, snapshot_id=snapshot_id)
        missing_base = pipeline.missing_provenance_keys(case, bundle)
        missing_forecast = pipeline.validate_forecast_provenance(case, bundle)
        need(not missing_base, 'AI handoff incomplete baseline provenance: ' + ', '.join(missing_base[:10]))
        need(not missing_forecast, 'AI handoff incomplete forecast provenance: ' + ', '.join(missing_forecast[:10]))
        rqs = metadata_fields.get('research_questions')
        if isinstance(rqs, list):
            source_ids = set(bundle.get('source_ids') or [])
            for i, item in enumerate(rqs):
                if isinstance(item, dict):
                    eids = item.get('evidence_ids') or []
                    need(set(eids) <= source_ids,
                         f'research_questions[{i}].evidence_ids not in archived source snapshot')
        meta_payload = {'stage': 'NEEDS_AI', 'kind': 'assumptions', 'not_human_review': True,
                        'snapshot_id': snapshot_id,
                        'warnings': warnings, 'metadata': metadata_fields,
                        'build_summary': {'forecast_check': info.get('forecast_check'),
                                          'model_applicability': info.get('model_applicability'),
                                          'bundle_digest': bundle['digest']},
                        'case_sha256': sha(canonical(case))}
        log = [f"structured assumptions handoff built and validated; warnings={len(warnings)}",
               f"model_applicability={info.get('model_applicability')}"]
    return {'status': 'PASSED', 'artifacts': [json_artifact(case), json_artifact(meta_payload)],
            'log': log, 'warnings': warnings}


def _stage_forecast(ctx):
    db = ctx['db']
    case_id, case = _case_artifact(ctx)
    snapshot_id = ctx.get('snapshot_id')
    ids = ctx['latest_outputs'].get('snapshot') or []
    if ids:
        snap = load_artifact_json(db, ids[0])
        if snapshot_id is None:
            snapshot_id = snap.get('snapshot_id')
        need(snapshot_id == snap.get('snapshot_id'), 'snapshot binding mismatch')
    compute = pipeline.compute(db, case, snapshot_id=snapshot_id)
    bundle = compute['bundle']
    if snapshot_id is not None:
        need(bundle.get('snapshot_id') == snapshot_id, 'forecast bundle snapshot binding mismatch')
    payload = {'stage': 'forecast', 'case_sha256': sha(canonical(case)), 'snapshot_id': snapshot_id,
               'case_artifact_id': case_id, 'model_formula_version': model_engine.MODEL_FORMULA_VERSION,
               'bundle_digest': bundle['digest'],
               'model_applicability': compute['model_applicability'],
               'falsification_conditions': compute['falsification_conditions'],
               'survival_scenarios': compute['survival_scenarios'],
               'missing_baseline_provenance': compute['missing_baseline_provenance'],
               'provenance_issues': compute['provenance_issues'],
               'missing_forecast_provenance': compute['missing_forecast_provenance'],
               'source_status': compute['source_status'], 'economic_status': compute['economic_status'],
               'review_state': compute['review_state'], 'review_context': compute['review_context'],
               'results': compute['results'],
               'source_ids': list(bundle.get('source_ids') or []),
               'warning': 'Forecast conditional on assumptions; arithmetic audits run in mathematical_audit stage.'}
    return {'status': 'PASSED', 'artifacts': [json_artifact(payload)],
            'log': [f"forecast scenarios={list(compute['results'])}; model={model_engine.MODEL_FORMULA_VERSION}",
                    f"survival_scenarios={sorted(compute['survival_scenarios'])}"]}


def _valuation_from_forecast(case, results, forecast_artifact_id=None):
    base = case['scenarios']['base']
    base_result = results['base']
    base_valued = base_result.get('status') == 'VALUED'
    stress_result = results['stress']
    survival = {name: r.get('survival_risk') for name, r in results.items() if r.get('status') == 'SURVIVAL_RISK'}
    combined = combined_stress(case['scenarios']['stress'], stress_result)
    if base_valued:
        bp = base_result['valuation']['per_share']; be = base_result['exit_price']
        combined['base_per_share'] = bp; combined['base_exit_value_per_share'] = be
        for row in combined.get('rows', []):
            if row.get('status') == 'OK':
                row['downside_vs_base'] = 1 - row['valuation_per_share'] / bp if bp > 0 else None
                row['exit_downside_vs_base'] = 1 - row['exit_value_per_share'] / be if be > 0 else None
    else:
        combined['base_per_share'] = None; combined['base_exit_value_per_share'] = None
    stress_valued = stress_result.get('status') == 'VALUED'
    combined['operating_stress_per_share'] = stress_result['valuation']['per_share'] if stress_valued else None
    combined['operating_stress_exit_value_per_share'] = stress_result['exit_price'] if stress_valued else None
    combined['operating_stress_survival_risk'] = stress_result.get('survival_risk')
    combined['operating_stress_status'] = stress_result.get('status')
    value_range = {
        'basis': 'Conditional bear/base/bull/stress scenario range; not a statistical confidence interval.',
        'currency': 'CNY',
        'per_share': {name: (results[name]['valuation']['per_share'] if results[name].get('status') == 'VALUED' else None)
                      for name in results},
        'exit_value_per_share': {name: (results[name]['exit_price'] if results[name].get('status') == 'VALUED' else None)
                                 for name in results},
        'base_buy_ceiling': base_result['buy_ceiling'] if base_valued else None,
        'price': base['price'], 'survival_scenarios': sorted(survival),
        'warning': 'Scenario ranges are conditional on assumptions, not probabilities or guarantees; survival-risk scenarios have no valuation.'}
    diag = pipeline.stress_diagnostics(base, case['scenarios']['stress'], base_result, stress_result)
    downside = {'basis': 'Stress scenario intrinsic value and loss proxy; not a maximum possible loss guarantee.',
                'stress_status': stress_result.get('status'),
                'stress_per_share': stress_result['valuation']['per_share'] if stress_valued else None,
                'stress_loss_vs_price': (max(0, min(1, 1 - stress_result['valuation']['per_share'] / base['price']))
                                         if (base_valued and stress_valued and base['price'] > 0) else None),
                'stress_survival_risk': stress_result.get('survival_risk'),
                'stress_diagnostics': diag, 'minimum_cash': base['minimum_cash']}
    sens = sensitivity(base, base_result, [.08, .09, .10, .11, .12], [.01, .02, .025, .03]) if base_valued else []
    nwc_s = nwc_sensitivity(base, base_result) if base_valued else []
    nwc_cls = nwc_classification_sensitivity(base, base_result) if base_valued else []
    return {'stage': 'valuation', 'case_sha256': sha(canonical(case)),
            'model_formula_version': model_engine.MODEL_FORMULA_VERSION,
            'scenario_status': {name: results[name].get('status') for name in results},
            'value_range': value_range, 'downside': downside, 'combined_stress': combined,
            'stress_diagnostics': diag, 'sensitivity': sens, 'nwc_sensitivity': nwc_s,
            'nwc_classification_sensitivity': nwc_cls, 'survival_scenarios': survival,
            'forecast_artifact_id': forecast_artifact_id,
            'warning': 'Conditional valuation outputs only; not a statistical confidence interval or trade recommendation.'}


def _stage_valuation(ctx):
    case_id, case = _case_artifact(ctx)
    ids = ctx['latest_outputs'].get('forecast') or []
    need(ids, 'forecast artifact missing')
    fc = load_artifact_json(ctx['db'], ids[0])
    need(fc.get('case_sha256') == sha(canonical(case)), 'forecast belongs to a different case')
    need(fc.get('model_formula_version') == model_engine.MODEL_FORMULA_VERSION,
         'forecast formula version mismatch')
    payload = _valuation_from_forecast(case, fc['results'], ids[0])
    return {'status': 'PASSED', 'artifacts': [json_artifact(payload)],
            'log': ['derived conditional valuation range, stress, combined stress and sensitivities']}


def _stage_mathematical_audit(ctx):
    db = ctx['db']
    case_id, case = _case_artifact(ctx)
    ids = ctx['latest_outputs'].get('forecast') or []
    need(ids, 'forecast artifact missing')
    fc = load_artifact_json(db, ids[0])
    need(fc.get('case_sha256') == sha(canonical(case)), 'forecast belongs to a different case')
    results = fc['results']
    indep, arith = {}, {}
    try:
        for name, model in case['scenarios'].items():
            if name not in results:
                raise ValueError('forecast missing scenario ' + name)
            indep[name] = independent_module.reconstruct(model, results[name])
            arith[name] = audit_model(model, results[name])
    except Exception as exc:
        raise ValueError('independent mathematical audit failed: ' + str(exc)) from None
    for name in case['scenarios']:
        if isinstance(indep.get(name), dict) and indep[name].get('status') not in (None, 'PASS'):
            raise ValueError('independent reconstruction did not pass for ' + name)
        if isinstance(arith.get(name), dict) and arith[name].get('arithmetic') != 'PASS':
            raise ValueError('second-path arithmetic audit did not pass for ' + name)
    payload = {'stage': 'mathematical_audit', 'status': 'PASS',
               'case_sha256': sha(canonical(case)), 'forecast_artifact_id': ids[0],
               'model_formula_version': model_engine.MODEL_FORMULA_VERSION,
               'independent_audit': indep, 'arithmetic_audit': arith,
               'audit_versions': {'decimal_reconstruction': independent_module.MODEL_FORMULA_VERSION,
                                  'arithmetic_reconciliation': audit_module.FORMULA_VERSION},
               'warning': 'Arithmetic reconstruction checks computation, not assumption truth.'}
    return {'status': 'PASSED', 'artifacts': [json_artifact(payload)],
            'log': ['independent Decimal reconstruction and second-path arithmetic audit PASSED for all scenarios']}


def _stage_needs_review(ctx):
    db = ctx['db']
    case_id, case = _case_artifact(ctx)
    snapshot_id = ctx.get('snapshot_id')
    bundle = pipeline.materialize(db, case, snapshot_id=snapshot_id)
    review, state = pipeline._review_lookup(db, case, bundle)
    mode = _research_mode(ctx['request'])
    base_payload = {'stage': 'NEEDS_REVIEW', 'case_sha256': sha(canonical(case)),
                    'bundle_sha256': bundle['digest'], 'review_state': state, 'research_mode': mode}
    if review is not None:
        payload = dict(base_payload, human_review_present=True, review_state='VALID',
                       review_sha256=sha(canonical(review)), reviewer=review.get('reviewer'),
                       source_status=review.get('source_status'), economic_status=review.get('economic_status'),
                       judgments=review.get('judgments'), risk_policy=review.get('risk_policy'),
                       warning='Local human attestation only; reviewer identity is not cryptographically authenticated.')
        return {'status': 'PASSED', 'artifacts': [json_artifact(payload)],
                'log': ['valid human review found for current case/bundle/formula context']}
    if mode in ('ordinary_research', 'deep_research'):
        if mode == 'ordinary_research':
            reason = ('ordinary_research mode: separate human review is not required for conditional research; '
                      'source/economic gates remain UNKNOWN without a valid human review and positive action is not certified')
            log = ['SKIPPED human review in ordinary_research mode (not human approval); gates remain unresolved; positive action disabled']
        else:
            reason = ('deep_research mode: current independent adversarial AI review is required, while separate human '
                      'action review is not requested; source/economic gates remain UNKNOWN and positive action is not certified')
            log = ['SKIPPED human review in deep_research mode (not human approval); independent adversarial review required; positive action disabled']
        payload = dict(base_payload, human_review_present=False, skip_reason=reason,
                       gate_effect='source/economic gates remain UNKNOWN/DEFER without a separately registered human review',
                       positive_action_certified=False,
                       warning='Human review skipped by explicit research_mode=' + mode + '; this is NOT a review pass.')
        return {'status': 'SKIPPED', 'artifacts': [json_artifact(payload)], 'log': [log[0]]}
    if ctx['request'].get('allow_unreviewed') is True:
        payload = dict(base_payload, human_review_present=False, allow_unreviewed=True,
                       gate_effect='source/economic gates remain UNKNOWN/DEFER without a separately registered human review',
                       warning='Human review skipped only by explicit allow_unreviewed; this is NOT a review pass.')
        return {'status': 'SKIPPED', 'artifacts': [json_artifact(payload)],
                'log': ['SKIPPED human review step by explicit allow_unreviewed; gates remain unresolved; not an approval']}
    payload = dict(base_payload, human_review_present=False,
                   required_action='Register a genuine human review via local CLI register-review, then resume workflow.',
                   warning='No valid human review bound to current case/bundle/context; workflow paused at NEEDS_REVIEW.')
    return {'status': 'NEEDS_REVIEW', 'artifacts': [json_artifact(payload)],
            'log': [f'NEEDS_REVIEW: review_state={state}; human review required unless allow_unreviewed is explicitly set']}


def _stage_opportunity_risk(ctx):
    db = ctx['db']
    case_id, case = _case_artifact(ctx)
    snapshot_id = ctx.get('snapshot_id')
    fids = ctx['latest_outputs'].get('forecast') or []
    need(fids, 'forecast artifact missing')
    fc = load_artifact_json(db, fids[0])
    alternatives = list(ctx['request'].get('alternative_run_ids') or [])
    mode = _research_mode(ctx['request'])
    ev = pipeline.evaluate(db, case, alternative_run_ids=alternatives, save=True, snapshot_id=snapshot_id,
                           research_mode=None if mode == 'legacy' else mode)
    need(ev.get('case_sha256') == fc.get('case_sha256'), 'evaluation case hash mismatch')
    need(ev.get('bundle_sha256') == fc.get('bundle_digest'), 'evaluation bundle hash differs from frozen forecast bundle')
    if canonical(ev.get('scenarios')) != canonical(fc.get('results')):
        raise ValueError('evaluation results differ from frozen forecast artifact')
    payload = ev
    return {'status': 'PASSED', 'artifacts': [json_artifact(payload)],
            'log': [f"evaluated opportunity/risk; decision={ev['decision']['action']}; run_id={ev.get('run_id')}"],
            'metadata': {'run_id': ev.get('run_id'), 'evaluation_artifact_id': None}}


def _stage_decision(ctx):
    from . import adversarial as adversarial_module
    db = ctx['db']
    eids = ctx['latest_outputs'].get('opportunity_risk') or []
    need(eids, 'base evaluation artifact missing')
    base_ev = load_artifact_json(db, eids[0])
    adv_summary = adversarial_module.summary_of_reviews(db, ctx['workflow_id'])
    research_mode = _research_mode(ctx['request'])
    final_result = pipeline.finalize_evaluation(
        base_ev, adversarial_review=adv_summary,
        research_mode=None if research_mode == 'legacy' else research_mode)
    decision = final_result.get('decision')
    need(isinstance(decision, dict), 'evaluation decision missing')
    need(decision.get('action') in ('BUY_REVIEW', 'HOLD', 'WATCH', 'SELL_REVIEW', 'REDUCE_REVIEW', 'DEFER'),
         'invalid decision action')
    need(decision.get('automatic_trade') is False, 'decision must not authorize automatic trading')
    payload = dict(final_result)
    payload.update({
        'stage': 'decision', 'workflow_id': ctx['workflow_id'], 'symbol': ctx['symbol'],
        'cutoff': ctx['cutoff'], 'action': decision['action'], 'reason': decision.get('reason'),
        'automatic_trade': False, 'run_id': final_result.get('run_id'),
        'evaluation_sha256': sha(canonical(base_ev)), 'evaluation_artifact_id': eids[0],
        'source_evaluation_artifact_id': eids[0],
        'warning': 'Research review action only; no automatic execution. DEFER is not a trade or hold recommendation.',
    })
    return {'status': 'PASSED', 'artifacts': [json_artifact(payload)],
            'log': [f"finalized decision={decision['action']}: {decision.get('reason')}; "
                    f"adversarial_gate={final_result['gates']['adversarial_review']['status']}; "
                    f"positive_action_gate={final_result['gates']['positive_action_certification']['status']}"],
            'metadata': {'run_id': final_result.get('run_id'), 'evaluation_artifact_id': eids[0]}}


def _research_mode(request):
    mode = request.get('research_mode') if isinstance(request, dict) else None
    return mode or 'legacy'


def _report_narrative_for(request, metadata):
    narrative = request.get('narrative') if isinstance(request, dict) else None
    if narrative is not None:
        return narrative
    metadata = metadata or {}
    if isinstance(metadata.get('narrative'), dict):
        return metadata['narrative']
    built = {}
    if isinstance(metadata.get('qualitative'), dict):
        built.update(copy.deepcopy(metadata['qualitative']))
    for key in ('business_analysis', 'industry_analysis', 'capital_allocation', 'counterarguments',
                'monitoring', 'key_evidence', 'unknowns'):
        if metadata.get(key) is not None:
            built[key] = copy.deepcopy(metadata[key])
    return built or None


def _stage_report(ctx):
    from . import report as report_module
    from . import adversarial as adversarial_module
    db = ctx['db']
    dids = ctx['latest_outputs'].get('decision') or []
    need(dids, 'decision/final evaluation artifact missing')
    ev = load_artifact_json(db, dids[0])
    result_artifact_id = dids[0]
    case_ids = ctx['latest_outputs'].get('NEEDS_AI') or []
    need(case_ids, 'case artifact missing for report')
    case_obj = load_artifact_json(db, case_ids[0])
    metadata = {}
    if len(case_ids) > 1:
        try:
            meta_obj = load_artifact_json(db, case_ids[1])
            metadata = meta_obj.get('metadata') or {}
        except Exception:
            metadata = {}
    narrative = _report_narrative_for(ctx['request'], metadata)
    adv_summary = adversarial_module.summary_of_reviews(db, ctx['workflow_id'])
    human_review_payload = None
    hr_ids = ctx['latest_outputs'].get('NEEDS_REVIEW') or []
    if hr_ids:
        try:
            human_review_payload = load_artifact_json(db, hr_ids[0], verify=True)
        except Exception:
            human_review_payload = None
    extra_questions = metadata.get('research_questions')
    draft = report_module.generate(ev, narrative, workflow_id=ctx['workflow_id'],
                                   source_result_artifact_id=result_artifact_id, case=case_obj,
                                   adversarial_review=adv_summary,
                                   extra_research_questions=extra_questions,
                                   human_review=human_review_payload)
    data_id = artifact_id('application/json', draft['data_bytes'])
    md_id = artifact_id(report_module.REPORT_MARKDOWN_MEDIA, draft['markdown_bytes'])
    final = report_module.generate(ev, narrative, workflow_id=ctx['workflow_id'],
                                   source_result_artifact_id=result_artifact_id, case=case_obj,
                                   adversarial_review=adv_summary,
                                   extra_research_questions=extra_questions,
                                   human_review=human_review_payload,
                                   artifact_ids={'report_data': data_id, 'report_markdown': md_id})
    manifest_bytes = canonical(final['manifest'])
    manifest_id = artifact_id('application/json', manifest_bytes)
    specs = [
        {'media_type': 'application/json', 'body': final['data_bytes']},
        {'media_type': report_module.REPORT_MARKDOWN_MEDIA, 'body': final['markdown_bytes']},
        {'media_type': 'application/json', 'body': manifest_bytes},
    ]
    return {'status': 'PASSED', 'artifacts': specs,
            'log': [f"program report generated: {len(final['manifest']['fields'])} fields, "
                    f"{len(final['manifest']['table_ids'])} tables; markdown+manifest hashed"],
            'metadata': {'report_data_artifact_id': data_id, 'report_markdown_artifact_id': md_id,
                         'report_manifest_artifact_id': manifest_id}}


def _stage_archive(ctx):
    db = ctx['db']
    latest = ctx['latest']
    for stage in STAGES[:-1]:
        row = latest.get(stage)
        if not row:
            raise ValueError('cannot archive: missing stage ' + stage)
        if row['status'] not in ('PASSED', 'SKIPPED'):
            raise ValueError(f'cannot archive: stage {stage} status={row["status"]}')
    # Verify every referenced artifact before writing archive manifest.
    artifacts = {}
    for stage in STAGES[:-1]:
        row = latest[stage]
        for aid in list(row['input_artifacts']) + list(row['output_artifacts']):
            meta = _meta(db, aid)
            artifacts[aid] = {'sha256': meta['sha256'], 'media_type': meta['media_type']}
    ev = None
    for aid in (latest.get('opportunity_risk') or {}).get('output_artifacts', []):
        try:
            candidate = load_artifact_json(db, aid)
            if isinstance(candidate, dict) and 'decision' in candidate:
                ev = candidate; break
        except Exception:
            pass
    stages_out = []
    for stage in STAGES[:-1]:
        r = latest[stage]
        stages_out.append({'stage': stage, 'status': r['status'], 'attempt': r['attempt'],
                           'input_digest': r['input_digest'], 'input_artifacts': r['input_artifacts'],
                           'output_artifacts': r['output_artifacts'], 'log': r['log'], 'error': r['error']})
    payload = {'schema': 'vip-workflow-archive-1', 'workflow_id': ctx['workflow_id'],
               'idempotency_key': ctx['request']['idempotency_key'], 'symbol': ctx['symbol'],
               'cutoff': ctx['cutoff'], 'request_digest': ctx.get('request_digest'),
               'run_id': (ev or {}).get('run_id'), 'stages': stages_out,
               'runtime': ctx.get('runtime'),
               'artifacts': artifacts, 'verification': {'status': 'PASS', 'artifacts_verified': len(artifacts)},
               'created': utc_now(),
               'warning': 'Content-addressed archive manifest verifies integrity, not source truth, reviewer identity or future returns.'}
    return {'status': 'PASSED', 'artifacts': [json_artifact(payload)],
            'log': [f"archived workflow with {len(artifacts)} verified artifacts"],
            'metadata': {'archive_manifest_artifact_id': None}}


STAGE_EXECUTORS = {
    'collect': _stage_collect,
    'normalize': _stage_normalize,
    'snapshot': _stage_snapshot,
    'historical_metrics': _stage_historical_metrics,
    'NEEDS_AI': _stage_needs_ai,
    'forecast': _stage_forecast,
    'valuation': _stage_valuation,
    'mathematical_audit': _stage_mathematical_audit,
    'NEEDS_REVIEW': _stage_needs_review,
    'opportunity_risk': _stage_opportunity_risk,
    'decision': _stage_decision,
    'report': _stage_report,
    'archive': _stage_archive,
}


def _make_ctx(db, wf, latest, input_ids):
    return {'db': db, 'workflow_id': wf['workflow_id'], 'request': wf['request'],
            'symbol': wf['symbol'], 'cutoff': wf['cutoff'], 'actual_period': wf['request'].get('actual_period'),
            'handoff_artifact_id': wf.get('handoff_artifact_id'),
            'snapshot_id': wf.get('snapshot_id'), 'request_digest': wf.get('request_digest'),
            'runtime': wf.get('runtime'),
            'latest': latest, 'input_artifacts': input_ids,
            'latest_outputs': {name: list(row['output_artifacts']) for name, row in latest.items()}}


def _reconcile_pointers(db, wf, latest):
    """Reconcile workflow pointer fields from latest completed stage artifacts (crash recovery)."""
    wf = copy.deepcopy(wf)
    changed = False
    def setv(key, value):
        nonlocal changed
        if value is not None and wf.get(key) != value:
            wf[key] = value; changed = True
    snap_row = latest.get('snapshot')
    if snap_row and snap_row['status'] == 'PASSED' and snap_row['output_artifacts']:
        try:
            snap = load_artifact_json(db, snap_row['output_artifacts'][0], verify=True)
            setv('snapshot_id', snap.get('snapshot_id'))
        except Exception:
            pass
    ev_row = latest.get('opportunity_risk')
    if ev_row and ev_row['status'] == 'PASSED' and ev_row['output_artifacts']:
        try:
            ev = load_artifact_json(db, ev_row['output_artifacts'][0], verify=True)
            setv('evaluation_artifact_id', ev_row['output_artifacts'][0])
            setv('run_id', ev.get('run_id'))
        except Exception:
            pass
    dec_row = latest.get('decision')
    if dec_row and dec_row['status'] == 'PASSED' and dec_row['output_artifacts']:
        try:
            dec = load_artifact_json(db, dec_row['output_artifacts'][0], verify=True)
            setv('decision_artifact_id', dec_row['output_artifacts'][0])
            setv('run_id', dec.get('run_id'))
        except Exception:
            pass
    rep_row = latest.get('report')
    if rep_row and rep_row['status'] == 'PASSED' and rep_row['output_artifacts']:
        ids = list(rep_row['output_artifacts'])
        if wf.get('report_artifact_ids') != ids:
            wf['report_artifact_ids'] = ids; changed = True
        data_id = md_id = manifest_id = None
        from . import report as report_module
        for aid in ids:
            try:
                art = load_artifact(db, aid, verify=True)
            except Exception:
                continue
            if art['media_type'] == report_module.REPORT_MARKDOWN_MEDIA:
                md_id = aid
            else:
                try:
                    obj = json.loads(art['body'].decode('utf-8'))
                except Exception:
                    continue
                if isinstance(obj, dict) and obj.get('schema') == report_module.REPORT_DATA_SCHEMA:
                    data_id = aid
                elif isinstance(obj, dict) and obj.get('schema') == report_module.REPORT_MANIFEST_SCHEMA:
                    manifest_id = aid
        setv('report_data_artifact_id', data_id); setv('report_markdown_artifact_id', md_id)
        setv('report_manifest_artifact_id', manifest_id)
    arch_row = latest.get('archive')
    if arch_row and arch_row['status'] == 'PASSED' and arch_row['output_artifacts']:
        setv('archive_manifest_artifact_id', arch_row['output_artifacts'][0])
    return wf, changed


def _workflow_integrity(db, wf, latest, verification, stages_out):
    problems = []
    if verification is not None and not verification.get('ok'):
        problems.append('artifact verification failed')
    # Stage statuses and required-gate rules.
    for stage, row in latest.items():
        if row['status'] == 'SKIPPED' and stage != 'NEEDS_REVIEW':
            problems.append('SKIPPED not allowed for ' + stage)
        if stage not in STAGE_INDEX or row['status'] not in STAGE_STATUSES:
            problems.append('invalid stage row enum: ' + str(stage))
    # A completed workflow must have every required stage with valid final status.
    if wf.get('recorded_status') == 'COMPLETED' or wf.get('status') == 'COMPLETED':
        for stage in STAGES:
            row = latest.get(stage)
            if row is None:
                problems.append('completed workflow missing stage: ' + stage)
            elif row['status'] not in ('PASSED', 'SKIPPED'):
                problems.append(f"completed workflow stage {stage} status={row['status']}")
            elif row['status'] == 'SKIPPED' and stage != 'NEEDS_REVIEW':
                problems.append('SKIPPED cannot replace required stage ' + stage)
    # Snapshot freezing and cross-stage binding checks.
    snap_row = latest.get('snapshot')
    if snap_row and snap_row['status'] == 'PASSED':
        try:
            need(len(snap_row['output_artifacts']) >= 1, 'snapshot artifact missing')
            snap = load_artifact_json(db, snap_row['output_artifacts'][0], verify=True)
            sid = snap.get('snapshot_id')
            if not sid:
                problems.append('snapshot artifact missing snapshot_id')
            else:
                if wf.get('snapshot_id') != sid:
                    problems.append('workflow snapshot_id differs from snapshot artifact')
                if snapshot_content_id(snap) != sid:
                    problems.append('snapshot artifact content ID mismatch')
                persisted = db.load_snapshot(sid)
                if persisted.get('snapshot_id') != sid:
                    problems.append('persisted snapshot reload mismatch')
        except Exception as exc:
            problems.append('persisted snapshot verification failed: ' + str(exc))
    fc_row = latest.get('forecast')
    if fc_row and fc_row['status'] == 'PASSED':
        try:
            fc = load_artifact_json(db, fc_row['output_artifacts'][0], verify=True)
            if wf.get('snapshot_id') and fc.get('snapshot_id') != wf.get('snapshot_id'):
                problems.append('forecast artifact snapshot binding mismatch')
            case_row = latest.get('NEEDS_AI')
            if case_row and case_row['output_artifacts']:
                case = load_artifact_json(db, case_row['output_artifacts'][0], verify=True)
                if fc.get('case_sha256') != sha(canonical(case)):
                    problems.append('forecast artifact case binding mismatch')
        except Exception as exc:
            problems.append('forecast artifact binding verification failed: ' + str(exc))
    return {'ok': not problems, 'problems': problems}


def _advance(db, wf, stop_after=None):
    need(getattr(db, 'schema_version', 0) >= 3, 'database schema migration required for workflow persistence')
    if stop_after is not None:
        need(stop_after in STAGE_INDEX, 'unknown stop_after stage: ' + str(stop_after))
    wf['runtime'] = _runtime_info(wf['request'])
    wf['awaiting'] = None
    # Recover pointers from committed stage outputs (crash between finish and workflow save).
    latest_all, _ = _latest_stages(db, wf['workflow_id'])
    wf, _ = _reconcile_pointers(db, wf, latest_all)
    wf['status'] = 'RUNNING'
    wf = _save_workflow(db, wf)
    for stage in STAGES:
        attempt = None
        finished = False
        expected_digest = ''
        input_ids = []
        latest = {}
        try:
            latest_all, counts = _latest_stages(db, wf['workflow_id'])
            latest = {k: v for k, v in latest_all.items() if STAGE_INDEX[k] <= STAGE_INDEX[stage]}
            # Retry handling for an interrupted RUNNING attempt.
            row = latest.get(stage)
            if row and row['status'] == 'RUNNING':
                _finish_stage(db, wf['workflow_id'], stage, row['attempt'], 'FAILED',
                              row['output_artifacts'], row['log'] + ['interrupted before completion'],
                              error='interrupted before completion')
                latest_all, counts = _latest_stages(db, wf['workflow_id'])
                latest = {k: v for k, v in latest_all.items() if STAGE_INDEX[k] <= STAGE_INDEX[stage]}
                row = latest.get(stage)
            expected_digest, input_ids = _expected_input(db, wf, stage, latest)
            if row and row['status'] in ('PASSED', 'SKIPPED'):
                if row['status'] == 'SKIPPED' and stage != 'NEEDS_REVIEW':
                    raise ValueError('SKIPPED is only allowed for explicit skipped human review step')
                if row['input_digest'] == expected_digest and _verify_outputs(db, row):
                    if stop_after == stage:
                        wf['status'] = 'PAUSED'
                        wf['awaiting'] = None
                        wf = _save_workflow(db, wf)
                        return _status_obj(db, wf, stop_after=stage)
                    continue
            # Reuse a paused stage when inputs/external state are unchanged (no duplicate attempts).
            if row and row['status'] in ('NEEDS_AI', 'NEEDS_REVIEW') and \
                    row['input_digest'] == expected_digest and _verify_outputs(db, row):
                wf['status'] = row['status']
                wf['paused_stage'] = stage
                wf['awaiting'] = ('structured_ai_handoff' if row['status'] == 'NEEDS_AI' else 'human_review')
                wf = _save_workflow(db, wf)
                return _status_obj(db, wf)
            attempt = max([r['attempt'] for r in _stage_rows(db, wf['workflow_id']) if r['stage'] == stage] or [0]) + 1
            started = utc_now()
            _insert_stage(db, wf['workflow_id'], stage, attempt, 'RUNNING', expected_digest,
                          input_ids, [], [], None, started)
            ctx = _make_ctx(db, wf, latest, input_ids)
            outcome = STAGE_EXECUTORS[stage](ctx)
            need(isinstance(outcome, dict), 'stage executor returned invalid outcome')
            status = outcome.get('status', 'PASSED')
            need(status in STAGE_STATUSES and status not in ('RUNNING', 'PENDING'),
                 'invalid stage outcome status: ' + str(status))
            log = list(outcome.get('log') or [])
            if outcome.get('warnings'):
                log.extend('WARNING: ' + str(w) for w in outcome['warnings'])
            if status == 'SKIPPED':
                need(log and stage == 'NEEDS_REVIEW',
                     'SKIPPED requires a reason and cannot replace required gates')
            output_ids = []
            for spec in outcome.get('artifacts') or []:
                need(isinstance(spec, dict) and 'media_type' in spec and 'body' in spec, 'invalid artifact spec')
                output_ids.append(save_artifact(db, spec['media_type'], spec['body']))
            error = outcome.get('error')
            _finish_stage(db, wf['workflow_id'], stage, attempt, status, output_ids, log, error)
            finished = True
            metadata = outcome.get('metadata') or {}
            if stage == 'snapshot' and metadata.get('snapshot_id'):
                wf['snapshot_id'] = metadata['snapshot_id']
            if stage == 'opportunity_risk':
                if metadata.get('run_id'):
                    wf['run_id'] = metadata.get('run_id')
                if output_ids:
                    wf['evaluation_artifact_id'] = output_ids[0]
            if stage == 'decision':
                if metadata.get('run_id'):
                    wf['run_id'] = metadata.get('run_id')
                if output_ids:
                    wf['decision_artifact_id'] = output_ids[0]
            if stage == 'report':
                wf['report_artifact_ids'] = list(output_ids)
                wf['report_data_artifact_id'] = metadata.get('report_data_artifact_id') or (output_ids[0] if output_ids else None)
                wf['report_markdown_artifact_id'] = metadata.get('report_markdown_artifact_id') or (output_ids[1] if len(output_ids) > 1 else None)
                wf['report_manifest_artifact_id'] = metadata.get('report_manifest_artifact_id') or (output_ids[2] if len(output_ids) > 2 else None)
            if stage == 'archive' and output_ids:
                wf['archive_manifest_artifact_id'] = output_ids[0]
            if status in ('NEEDS_AI', 'NEEDS_REVIEW'):
                wf['status'] = status
                wf['paused_stage'] = stage
                wf['awaiting'] = 'structured_ai_handoff' if status == 'NEEDS_AI' else 'human_review'
                wf = _save_workflow(db, wf)
                return _status_obj(db, wf)
            if status == 'FAILED':
                wf['status'] = 'FAILED'
                wf['awaiting'] = None
                wf['failed_stage'] = stage
                wf = _save_workflow(db, wf)
                return _status_obj(db, wf)
            wf['paused_stage'] = None
            wf = _save_workflow(db, wf)
            if stop_after == stage:
                wf['status'] = 'PAUSED'
                wf['awaiting'] = None
                wf = _save_workflow(db, wf)
                return _status_obj(db, wf, stop_after=stage)
        except KeyboardInterrupt:
            # Leave the RUNNING record in place so a later resume can detect interruption.
            raise
        except Exception as exc:
            try:
                if attempt is not None and not finished:
                    _finish_stage(db, wf['workflow_id'], stage, attempt, 'FAILED', [],
                                  ['stage failed: ' + str(exc)], error=str(exc))
                elif attempt is None:
                    attempt = max([r['attempt'] for r in _stage_rows(db, wf['workflow_id']) if r['stage'] == stage] or [0]) + 1
                    now = utc_now()
                    _insert_stage(db, wf['workflow_id'], stage, attempt, 'FAILED', expected_digest,
                                  input_ids, [], ['stage failed: ' + str(exc)], str(exc), now, now)
            except Exception:
                pass
            wf['status'] = 'FAILED'
            wf['awaiting'] = None
            wf['failed_stage'] = stage
            wf['error'] = str(exc)
            try:
                wf = _save_workflow(db, wf)
            except Exception:
                pass
            if isinstance(exc, ArchiveIntegrityError):
                raise
            return _status_obj(db, wf)
    mode = _research_mode(wf['request'])
    if mode in ('deep_research', 'formal_action_review'):
        from . import adversarial as adversarial_module
        try:
            summary = adversarial_module.summary_of_reviews(db, wf['workflow_id'])
            adv_gate = pipeline.adversarial_review_gate(summary)
        except Exception:
            adv_gate = pipeline.adversarial_review_gate(None)
        if adv_gate.get('status') != 'PASS':
            wf['status'] = 'NEEDS_ADVERSARIAL_REVIEW'
            wf['awaiting'] = 'adversarial_review'
            wf['paused_stage'] = None
            wf['failed_stage'] = None
            wf['error'] = None
            wf = _save_workflow(db, wf)
            return _status_obj(db, wf)
    wf['status'] = 'COMPLETED'
    wf['awaiting'] = None
    wf['paused_stage'] = None
    wf['failed_stage'] = None
    wf['error'] = None
    wf = _save_workflow(db, wf)
    return _status_obj(db, wf)


def _status_obj(db, wf, verify=True, stop_after=None, idempotent_replay=None):
    workflow_id = wf['workflow_id']
    all_rows = _stage_rows(db, workflow_id)
    latest = {}
    counts = {}
    for row in all_rows:
        counts[row['stage']] = counts.get(row['stage'], 0) + 1
        if row['stage'] not in latest or row['attempt'] > latest[row['stage']]['attempt']:
            latest[row['stage']] = row
    wf, _ = _reconcile_pointers(db, wf, latest)
    verification = verify_artifacts(db, workflow_id) if verify else None
    stages_out = []
    upstream_stale = False
    any_stale = False
    for stage in STAGES:
        row = latest.get(stage)
        try:
            expected_digest, input_ids = _expected_input(db, wf, stage, latest, tolerant=True)
        except Exception:
            expected_digest, input_ids = None, []
        if row is None:
            status = 'PENDING'
            stale = upstream_stale
            any_stale = any_stale or upstream_stale
            stages_out.append({'name': stage, 'stage': stage, 'status': status, 'recorded_status': 'PENDING',
                               'attempt': 0, 'attempts': 0, 'stale': stale,
                               'input_digest': None, 'expected_input_digest': expected_digest,
                               'input_artifacts': [], 'output_artifacts': [], 'log': [], 'error': None,
                               'started': None, 'finished': None})
            continue
        artifacts_ok = all(_artifact_verification_error(db, aid) is None
                           for aid in list(row['output_artifacts']) + list(row['input_artifacts']))
        input_changed = row['input_digest'] != expected_digest
        stale = bool(upstream_stale or input_changed or not artifacts_ok or
                     row['status'] in ('NEEDS_AI', 'NEEDS_REVIEW', 'FAILED', 'RUNNING'))
        recorded = row['status']
        if recorded in ('PASSED', 'SKIPPED') and stale:
            status = 'INVALIDATED'
        else:
            status = recorded
        if stale and recorded in ('NEEDS_AI', 'NEEDS_REVIEW', 'FAILED'):
            status = recorded
        stages_out.append({'name': stage, 'stage': stage, 'status': status, 'recorded_status': recorded,
                           'attempt': row['attempt'], 'attempts': counts.get(stage, 0), 'stale': stale,
                           'input_digest': row['input_digest'], 'expected_input_digest': expected_digest,
                           'input_artifacts': row['input_artifacts'], 'output_artifacts': row['output_artifacts'],
                           'log': row['log'], 'error': row['error'], 'started': row['started'],
                           'finished': row['finished']})
        if recorded in ('PASSED', 'SKIPPED') and stale:
            upstream_stale = True
        elif recorded in ('NEEDS_AI', 'NEEDS_REVIEW', 'FAILED', 'RUNNING'):
            upstream_stale = True
        any_stale = any_stale or stale
    integrity = _workflow_integrity(db, wf, latest, verification, stages_out)
    effective_status = wf['status']
    if effective_status == 'COMPLETED' and any_stale:
        effective_status = 'STALE'
    if not integrity['ok'] and effective_status not in ('FAILED',):
        # Recorded COMPLETED/PAUSED with integrity problems is not trustworthy.
        effective_status = 'CORRUPT'
    from . import adversarial as adversarial_module
    try:
        adv_summary = adversarial_module.summary_of_reviews(db, workflow_id)
        adv_gate = pipeline.adversarial_review_gate(adv_summary)
    except Exception as exc:
        adv_summary = {'present': False, 'stale': True, 'warning': 'adversarial summary unavailable: ' + str(exc)}
        adv_gate = pipeline.adversarial_review_gate(None)
    final_gates = None; final_action = None; final_reason = None
    dec_row = latest.get('decision')
    dec_effective = next((s for s in stages_out if s['name'] == 'decision'), None)
    decision_current = bool(dec_effective and dec_effective['status'] == 'PASSED' and
                            not dec_effective.get('stale') and effective_status not in ('STALE', 'CORRUPT', 'FAILED'))
    if decision_current and dec_row and dec_row['status'] == 'PASSED' and dec_row['output_artifacts']:
        try:
            dec_result = load_artifact_json(db, dec_row['output_artifacts'][0], verify=True)
            final_gates = dec_result.get('gates')
            final_action = (dec_result.get('decision') or {}).get('action')
            final_reason = (dec_result.get('decision') or {}).get('reason')
        except Exception:
            final_gates = None; final_action = None; final_reason = None
    decision_summary_masked = bool((dec_row is not None or final_gates is not None) and not decision_current)
    if decision_summary_masked:
        final_gates = None; final_action = None; final_reason = None
    out = {
        'workflow_id': workflow_id, 'idempotency_key': wf['idempotency_key'],
        'research_mode': _research_mode(wf['request']), 'awaiting': wf.get('awaiting'),
        'symbol': wf['symbol'], 'cutoff': wf['cutoff'], 'status': effective_status,
        'recorded_status': wf['status'], 'request_digest': wf['request_digest'],
        'snapshot_id': wf.get('snapshot_id'), 'run_id': wf.get('run_id'),
        'handoff_artifact_id': wf.get('handoff_artifact_id'),
        'evaluation_artifact_id': wf.get('evaluation_artifact_id'),
        'decision_artifact_id': wf.get('decision_artifact_id'),
        'report_artifact_ids': list(wf.get('report_artifact_ids') or []),
        'report_data_artifact_id': wf.get('report_data_artifact_id'),
        'report_markdown_artifact_id': wf.get('report_markdown_artifact_id'),
        'report_manifest_artifact_id': wf.get('report_manifest_artifact_id'),
        'archive_manifest_artifact_id': wf.get('archive_manifest_artifact_id'),
        'created': wf.get('created'), 'updated': wf.get('updated'),
        'runtime': wf.get('runtime') or _runtime_info(wf['request']),
        'stage_order': list(STAGES), 'stages': stages_out,
        'stage_status': {s['name']: s['status'] for s in stages_out},
        'artifact_verification': verification,
        'integrity_ok': bool(integrity['ok']),
        'integrity_problems': integrity['problems'],
        'adversarial_review': adv_summary,
        'adversarial_review_gate': adv_gate,
        'decision_action': final_action, 'decision_reason': final_reason,
        'positive_action_certification': (final_gates or {}).get('positive_action_certification'),
        'positive_action_certified': bool(((final_gates or {}).get('positive_action_certification') or {}).get('status') == 'PASS'),
        'attempt_history': [{'stage': r['stage'], 'attempt': r['attempt'], 'status': r['status'],
                             'input_digest': r['input_digest'], 'input_artifacts': r['input_artifacts'],
                             'output_artifacts': r['output_artifacts'], 'log': r['log'],
                             'error': r['error'], 'started': r['started'], 'finished': r['finished']}
                            for r in all_rows],
        'warnings': (['Workflow outputs are conditional research artifacts, not automatic trades or guarantees.'] +
                     (['Research mode ordinary_research: conditional research only; no human review or positive action certification is claimed.']
                      if _research_mode(wf['request']) == 'ordinary_research' else
                      ['Research mode deep_research: requires current independent adversarial AI review; no human action review or positive action certification is claimed.']
                      if _research_mode(wf['request']) == 'deep_research' else
                      ['Research mode formal_action_review: positive action certification requires separate human review, current adversarial review with no unresolved CRITICAL/MAJOR findings, and all deterministic gates.']
                      if _research_mode(wf['request']) == 'formal_action_review' else []) +
                     list(adv_gate.get('disclosure') or []) +
                     list((((final_gates or {}).get('positive_action_certification') or {}).get('disclosure')) or []) +
                     (['Decision summary withheld: decision/report artifacts are stale or not current; resume before relying on action or positive-action certification.']
                      if decision_summary_masked else [])),
    }
    if stop_after is not None:
        out['stopped_after'] = stop_after
    if idempotent_replay is not None:
        out['idempotent_replay'] = idempotent_replay
    return out


@serialized
def start(db, request, stop_after=None):
    """Start a workflow, or replay/update it when the same idempotency key is reused."""
    need(getattr(db, 'schema_version', 0) >= 3, 'database schema migration required for workflow persistence')
    if stop_after is not None:
        need(stop_after in STAGE_INDEX, 'unknown stop_after stage: ' + str(stop_after))
    req = _normalize_request(request)
    request_digest = sha(canonical(req))
    wid = workflow_id_for(req)
    by_key = db.db.execute('SELECT id FROM workflows WHERE idempotency_key=?', (req['idempotency_key'],)).fetchone()
    if by_key is not None and by_key['id'] != wid:
        raise ValueError('idempotency key already used for a different symbol/cutoff')
    existing = db.db.execute('SELECT * FROM workflows WHERE id=?', (wid,)).fetchone()
    if existing is not None:
        wf = _load_workflow(db, wid)
        if wf['request_digest'] == request_digest:
            state = _status_obj(db, wf, stop_after=stop_after, idempotent_replay=True)
            return state
        # Same workflow identity (idempotency_key+symbol+cutoff) but changed inputs/options:
        # update request and invalidate/recompute downstream while retaining old attempts/artifacts.
        wf = _apply_request(db, wf, req)
        return _advance(db, wf, stop_after=stop_after)
    handoff_id = _make_handoff_artifact(db, req)
    now = utc_now()
    wf = {'workflow_id': wid, 'idempotency_key': req['idempotency_key'], 'symbol': req['symbol'],
          'cutoff': req['cutoff'], 'request': req, 'request_digest': request_digest, 'status': 'PENDING',
          'handoff_artifact_id': handoff_id, 'snapshot_id': None, 'run_id': None,
          'evaluation_artifact_id': None, 'decision_artifact_id': None,
          'report_artifact_ids': [], 'archive_manifest_artifact_id': None,
          'runtime': _runtime_info(req), 'created': now, 'updated': now}
    body = canonical(wf)
    with db.db:
        db.db.execute('INSERT INTO workflows(id,idempotency_key,symbol,cutoff,request_digest,status,body,digest,created,updated) '
                      'VALUES(?,?,?,?,?,?,?,?,?,?)',
                      (wid, req['idempotency_key'], req['symbol'], req['cutoff'], request_digest,
                       'PENDING', body, sha(body), now, now))
    return _advance(db, wf, stop_after=stop_after)


def _apply_request(db, wf, new_request):
    need(new_request['idempotency_key'] == wf['idempotency_key'], 'request idempotency_key mismatch')
    need(new_request['symbol'] == wf['symbol'] and new_request['cutoff'] == wf['cutoff'],
         'request symbol/cutoff cannot change within a workflow; use a new idempotency_key')
    wf = copy.deepcopy(wf)
    wf['request'] = new_request
    wf['request_digest'] = sha(canonical(new_request))
    wf['handoff_artifact_id'] = _make_handoff_artifact(db, new_request)
    wf['runtime'] = _runtime_info(new_request)
    return _save_workflow(db, wf)


def status(db, workflow_id, verify=True):
    try:
        wf = _load_workflow(db, workflow_id)
        return _status_obj(db, wf, verify=verify)
    except ArchiveIntegrityError as exc:
        return {'workflow_id': workflow_id, 'status': 'CORRUPT', 'recorded_status': 'CORRUPT',
                'integrity_ok': False, 'integrity_problems': [str(exc)], 'error': str(exc),
                'artifact_verification': {'ok': False, 'errors': [{'error': str(exc)}]},
                'stages': [], 'stage_status': {}, 'stage_order': list(STAGES),
                'attempt_history': [], 'warnings': ['Workflow record failed integrity verification.']}


get_status = status
research_status = status


@serialized
def resume(db, workflow_id, request=None, stop_after=None):
    wf = _load_workflow(db, workflow_id)
    if request is not None:
        need(isinstance(request, dict), 'resume request must be an object')
        merged = copy.deepcopy(wf['request'])
        for k, v in request.items():
            if k in ('idempotency_key', 'symbol', 'cutoff'):
                need(v == wf[k], 'resume request cannot change ' + k)
            else:
                merged[k] = copy.deepcopy(v)
        need(not ('case' in merged and 'assumptions' in merged), 'request cannot contain both case and assumptions')
        merged = _normalize_request(merged)
        if sha(canonical(merged)) != wf['request_digest']:
            wf = _apply_request(db, wf, merged)
    return _advance(db, wf, stop_after=stop_after)


research_resume = resume


@serialized
def submit_assumptions(db, workflow_id, assumptions=None, case=None, narrative=None, run=True):
    """Submit structured AI assumptions or case for a workflow; publishes new handoff artifact."""
    need((assumptions is not None) != (case is not None), 'provide exactly one of assumptions or case')
    wf = _load_workflow(db, workflow_id)
    req = copy.deepcopy(wf['request'])
    req.pop('case', None); req.pop('assumptions', None)
    if assumptions is not None:
        need(isinstance(assumptions, dict), 'assumptions must be an object')
        req['assumptions'] = copy.deepcopy(assumptions)
    else:
        need(isinstance(case, dict), 'case must be an object')
        req['case'] = copy.deepcopy(case)
    if narrative is not None:
        need(isinstance(narrative, dict), 'narrative must be an object')
        req['narrative'] = copy.deepcopy(narrative)
    req = _normalize_request(req)
    if sha(canonical(req)) != wf['request_digest']:
        wf = _apply_request(db, wf, req)
    if run:
        return _advance(db, wf)
    return _status_obj(db, wf)


submit_handoff = submit_assumptions


@serialized
def update_request(db, workflow_id, request, run=True):
    """Update workflow inputs/options and invalidate downstream stages as needed."""
    wf = _load_workflow(db, workflow_id)
    merged = copy.deepcopy(wf['request'])
    need(isinstance(request, dict), 'request must be an object')
    for k, v in request.items():
        if k in ('idempotency_key', 'symbol', 'cutoff'):
            need(v == wf[k], 'request update cannot change ' + k)
        else:
            merged[k] = copy.deepcopy(v)
    need(not ('case' in merged and 'assumptions' in merged), 'request cannot contain both case and assumptions')
    merged = _normalize_request(merged)
    if sha(canonical(merged)) != wf['request_digest']:
        wf = _apply_request(db, wf, merged)
    if run:
        return _advance(db, wf)
    return _status_obj(db, wf)


def list_workflows(db):
    need(getattr(db, 'schema_version', 0) >= 3, 'database schema migration required for workflow persistence')
    out = []
    for row in db.db.execute('SELECT id FROM workflows ORDER BY created,id'):
        try:
            wf = _load_workflow(db, row['id'])
        except Exception as exc:
            out.append({'workflow_id': row['id'], 'status': 'CORRUPT', 'error': str(exc)})
            continue
        out.append({'workflow_id': wf['workflow_id'], 'idempotency_key': wf['idempotency_key'],
                    'symbol': wf['symbol'], 'cutoff': wf['cutoff'], 'status': wf['status'],
                    'snapshot_id': wf.get('snapshot_id'), 'run_id': wf.get('run_id'),
                    'created': wf.get('created'), 'updated': wf.get('updated')})
    return out


def verify_workflow(db, workflow_id):
    ver = verify_artifacts(db, workflow_id)
    try:
        st = status(db, workflow_id, verify=False)
    except Exception as exc:
        return {'ok': False, 'workflow_id': workflow_id, 'status': 'CORRUPT', 'error': str(exc),
                'artifact_verification': ver, 'stages': []}
    stale_final = any(s['status'] == 'INVALIDATED' for s in st.get('stages', []))
    ok = bool(ver['ok'] and st.get('integrity_ok') and not stale_final
              and st.get('status') not in ('CORRUPT', 'STALE'))
    return {'ok': ok, 'workflow_id': workflow_id, 'status': st['status'],
            'integrity_ok': st.get('integrity_ok'), 'integrity_problems': st.get('integrity_problems'),
            'stale_stages': [s['name'] for s in st.get('stages', []) if s['status'] == 'INVALIDATED'],
            'artifact_verification': ver, 'stages': st['stages']}


research_start = start



def submit_adversarial_review(db, workflow_id, review):
    from . import adversarial
    return adversarial.submit_review(db, workflow_id, review)


def submit_review_response(db, workflow_id, review_id, response):
    from . import adversarial
    return adversarial.submit_response(db, workflow_id, review_id, response)


def list_adversarial_reviews(db, workflow_id):
    from . import adversarial
    return adversarial.summary_of_reviews(db, workflow_id)


def get_adversarial_bindings(db, workflow_id):
    from . import adversarial
    return adversarial.current_bindings(db, workflow_id)


def verify_workflow_report(db, workflow_id):
    from . import report
    return report.verify_stored_report(db, workflow_id)


def get_workflow_report(db, workflow_id):
    from . import report
    st = status(db, workflow_id, verify=True)
    ids = st.get('report_artifact_ids') or []
    need(ids, 'workflow report artifacts missing')
    data = manifest = None
    markdown = None
    for aid in ids:
        art = load_artifact(db, aid, verify=True)
        if art['media_type'] == report.REPORT_MARKDOWN_MEDIA:
            markdown = art['body'].decode('utf-8')
            continue
        try:
            obj = json.loads(art['body'].decode('utf-8'))
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get('schema') == report.REPORT_DATA_SCHEMA:
            data = obj
        elif isinstance(obj, dict) and obj.get('schema') == report.REPORT_MANIFEST_SCHEMA:
            manifest = obj
    need(data is not None and manifest is not None and markdown is not None,
         'workflow report data/markdown/manifest artifacts missing')
    return {'workflow_id': workflow_id, 'run_id': st.get('run_id'), 'status': st.get('status'),
            'report_artifact_ids': ids, 'manifest': manifest, 'report_data': data,
            'markdown': markdown, 'verification': report.verify_stored_report(db, workflow_id)}
