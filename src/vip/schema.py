"""SQLite schema definitions and read-only schema classification.

Schema versions use ``PRAGMA user_version``:
- 0 (legacy): unversioned V3 schema created before P0-03; raw, facts, filings,
  runs required, reviews optional, exact column definitions.
- 1: baseline schema reached by the 0 -> 1 migration (reviews and fact_lookup
  guaranteed). Kept readable and explicitly migratable.
- 2: adds raw observation times (first/last retrieved), persisted formal
  snapshots with exact fact IDs, and run -> snapshot binding. Kept readable and
  explicitly migratable.
- 3 (current): adds persistent research workflows, append-only stage attempts
  and content-addressed artifacts for resumable research, invalidation and
  report/audit hashing. Created for new databases or reached via 0->1->2->3 /
  1->2->3 / 2->3 migrations.

Callers must validate the schema before writing. Structural mismatch is never
hidden behind CREATE TABLE IF NOT EXISTS.
"""
import hashlib
import json
import re
import sqlite3

CURRENT_SCHEMA_VERSION = 3
LEGACY_SCHEMA_VERSION = 0
SUPPORTED_SCHEMA_VERSIONS = (0, 1, 2, CURRENT_SCHEMA_VERSION)

RAW_DDL = (
    'CREATE TABLE raw(id TEXT PRIMARY KEY, provider TEXT NOT NULL, kind TEXT NOT NULL, '
    'symbol TEXT NOT NULL, url TEXT NOT NULL, retrieved TEXT NOT NULL, origin TEXT NOT NULL, '
    'digest TEXT NOT NULL, body BLOB NOT NULL)'
)
FACTS_DDL = (
    'CREATE TABLE facts(id TEXT PRIMARY KEY, raw_id TEXT NOT NULL REFERENCES raw(id), '
    'symbol TEXT NOT NULL, metric TEXT NOT NULL, period TEXT NOT NULL, published TEXT NOT NULL, '
    'scope TEXT NOT NULL, unit TEXT NOT NULL, value REAL NOT NULL, raw_value TEXT NOT NULL, '
    'raw_unit TEXT NOT NULL, locator TEXT NOT NULL)'
)
FACT_LOOKUP_DDL = 'CREATE INDEX fact_lookup ON facts(symbol,metric,period,published)'
FILINGS_DDL = (
    'CREATE TABLE filings(id TEXT PRIMARY KEY, raw_id TEXT NOT NULL REFERENCES raw(id), '
    'symbol TEXT NOT NULL, published TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL)'
)
RUNS_DDL = (
    'CREATE TABLE runs(id TEXT PRIMARY KEY, symbol TEXT NOT NULL, cutoff TEXT NOT NULL, '
    'body BLOB NOT NULL, created TEXT NOT NULL)'
)
REVIEWS_DDL = 'CREATE TABLE reviews(case_id TEXT PRIMARY KEY, body BLOB NOT NULL, digest TEXT NOT NULL)'
RAW_OBSERVATIONS_DDL = (
    'CREATE TABLE raw_observations(raw_id TEXT PRIMARY KEY REFERENCES raw(id), '
    'first_retrieved TEXT NOT NULL, last_retrieved TEXT NOT NULL, first_retrieved_quality TEXT NOT NULL)'
)
SNAPSHOTS_DDL = (
    'CREATE TABLE snapshots(snapshot_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, cutoff TEXT NOT NULL, '
    'body BLOB NOT NULL, digest TEXT NOT NULL, created TEXT NOT NULL)'
)
SNAPSHOT_FACTS_DDL = (
    'CREATE TABLE snapshot_facts(snapshot_id TEXT NOT NULL REFERENCES snapshots(snapshot_id), '
    'fact_id TEXT NOT NULL REFERENCES facts(id), metric TEXT NOT NULL, period TEXT NOT NULL, '
    'scope TEXT NOT NULL, unit TEXT NOT NULL, value REAL NOT NULL, PRIMARY KEY(snapshot_id, fact_id))'
)
RUN_SNAPSHOTS_DDL = (
    'CREATE TABLE run_snapshots(run_id TEXT PRIMARY KEY REFERENCES runs(id), '
    'snapshot_id TEXT NOT NULL REFERENCES snapshots(snapshot_id))'
)
V2_TABLE_DDLS = (RAW_OBSERVATIONS_DDL, SNAPSHOTS_DDL, SNAPSHOT_FACTS_DDL, RUN_SNAPSHOTS_DDL)
WORKFLOWS_DDL = (
    'CREATE TABLE workflows(id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE, '
    'symbol TEXT NOT NULL, cutoff TEXT NOT NULL, request_digest TEXT NOT NULL, status TEXT NOT NULL, '
    'body BLOB NOT NULL, digest TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL)'
)
WORKFLOW_STAGE_NAMES = ('collect', 'normalize', 'snapshot', 'historical_metrics', 'NEEDS_AI', 'forecast',
                         'valuation', 'mathematical_audit', 'NEEDS_REVIEW', 'opportunity_risk', 'decision',
                         'report', 'archive')
WORKFLOW_STAGE_STATUSES = ('PENDING', 'RUNNING', 'PASSED', 'FAILED', 'NEEDS_AI', 'NEEDS_REVIEW', 'SKIPPED')


def workflow_stage_digest(workflow_id, stage, attempt, status, input_digest, input_artifacts,
                          output_artifacts, log, error, started, finished):
    payload = {'workflow_id': workflow_id, 'stage': stage, 'attempt': int(attempt), 'status': status,
               'input_digest': input_digest, 'input_artifacts': list(input_artifacts),
               'output_artifacts': list(output_artifacts), 'log': list(log), 'error': error,
               'started': started, 'finished': finished}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                     separators=(',', ':')).encode()).hexdigest()


WORKFLOW_STAGES_DDL = (
    'CREATE TABLE workflow_stages(workflow_id TEXT NOT NULL REFERENCES workflows(id), '
    'stage TEXT NOT NULL, attempt INTEGER NOT NULL, status TEXT NOT NULL, input_digest TEXT NOT NULL, '
    'input_artifacts TEXT NOT NULL, output_artifacts TEXT NOT NULL, log TEXT NOT NULL, error TEXT, '
    'started TEXT NOT NULL, finished TEXT, digest TEXT NOT NULL, PRIMARY KEY(workflow_id, stage, attempt))'
)
ARTIFACTS_DDL = (
    'CREATE TABLE artifacts(id TEXT PRIMARY KEY, media_type TEXT NOT NULL, sha256 TEXT NOT NULL, '
    'body BLOB NOT NULL, created TEXT NOT NULL)'
)
V3_TABLE_DDLS = (WORKFLOWS_DDL, WORKFLOW_STAGES_DDL, ARTIFACTS_DDL)

# Exact column signatures: (name, declared_type, notnull, pk_position).
TABLE_COLUMNS = {
    'raw': (
        ('id', 'TEXT', 0, 1), ('provider', 'TEXT', 1, 0), ('kind', 'TEXT', 1, 0),
        ('symbol', 'TEXT', 1, 0), ('url', 'TEXT', 1, 0), ('retrieved', 'TEXT', 1, 0),
        ('origin', 'TEXT', 1, 0), ('digest', 'TEXT', 1, 0), ('body', 'BLOB', 1, 0),
    ),
    'facts': (
        ('id', 'TEXT', 0, 1), ('raw_id', 'TEXT', 1, 0), ('symbol', 'TEXT', 1, 0),
        ('metric', 'TEXT', 1, 0), ('period', 'TEXT', 1, 0), ('published', 'TEXT', 1, 0),
        ('scope', 'TEXT', 1, 0), ('unit', 'TEXT', 1, 0), ('value', 'REAL', 1, 0),
        ('raw_value', 'TEXT', 1, 0), ('raw_unit', 'TEXT', 1, 0), ('locator', 'TEXT', 1, 0),
    ),
    'filings': (
        ('id', 'TEXT', 0, 1), ('raw_id', 'TEXT', 1, 0), ('symbol', 'TEXT', 1, 0),
        ('published', 'TEXT', 1, 0), ('title', 'TEXT', 1, 0), ('url', 'TEXT', 1, 0),
    ),
    'runs': (
        ('id', 'TEXT', 0, 1), ('symbol', 'TEXT', 1, 0), ('cutoff', 'TEXT', 1, 0),
        ('body', 'BLOB', 1, 0), ('created', 'TEXT', 1, 0),
    ),
    'reviews': (
        ('case_id', 'TEXT', 0, 1), ('body', 'BLOB', 1, 0), ('digest', 'TEXT', 1, 0),
    ),
    'raw_observations': (
        ('raw_id', 'TEXT', 0, 1), ('first_retrieved', 'TEXT', 1, 0), ('last_retrieved', 'TEXT', 1, 0),
        ('first_retrieved_quality', 'TEXT', 1, 0),
    ),
    'snapshots': (
        ('snapshot_id', 'TEXT', 0, 1), ('symbol', 'TEXT', 1, 0), ('cutoff', 'TEXT', 1, 0),
        ('body', 'BLOB', 1, 0), ('digest', 'TEXT', 1, 0), ('created', 'TEXT', 1, 0),
    ),
    'snapshot_facts': (
        ('snapshot_id', 'TEXT', 1, 1), ('fact_id', 'TEXT', 1, 2), ('metric', 'TEXT', 1, 0),
        ('period', 'TEXT', 1, 0), ('scope', 'TEXT', 1, 0), ('unit', 'TEXT', 1, 0), ('value', 'REAL', 1, 0),
    ),
    'run_snapshots': (
        ('run_id', 'TEXT', 0, 1), ('snapshot_id', 'TEXT', 1, 0),
    ),
    'workflows': (
        ('id', 'TEXT', 0, 1), ('idempotency_key', 'TEXT', 1, 0), ('symbol', 'TEXT', 1, 0),
        ('cutoff', 'TEXT', 1, 0), ('request_digest', 'TEXT', 1, 0), ('status', 'TEXT', 1, 0),
        ('body', 'BLOB', 1, 0), ('digest', 'TEXT', 1, 0), ('created', 'TEXT', 1, 0), ('updated', 'TEXT', 1, 0),
    ),
    'workflow_stages': (
        ('workflow_id', 'TEXT', 1, 1), ('stage', 'TEXT', 1, 2), ('attempt', 'INTEGER', 1, 3),
        ('status', 'TEXT', 1, 0), ('input_digest', 'TEXT', 1, 0), ('input_artifacts', 'TEXT', 1, 0),
        ('output_artifacts', 'TEXT', 1, 0), ('log', 'TEXT', 1, 0), ('error', 'TEXT', 0, 0),
        ('started', 'TEXT', 1, 0), ('finished', 'TEXT', 0, 0), ('digest', 'TEXT', 1, 0),
    ),
    'artifacts': (
        ('id', 'TEXT', 0, 1), ('media_type', 'TEXT', 1, 0), ('sha256', 'TEXT', 1, 0),
        ('body', 'BLOB', 1, 0), ('created', 'TEXT', 1, 0),
    ),
}
REQUIRED_TABLES = ('raw', 'facts', 'filings', 'runs')
LEGACY_ALLOWED_TABLES = frozenset(REQUIRED_TABLES) | {'reviews'}
V1_TABLES = frozenset(REQUIRED_TABLES) | {'reviews'}
V2_TABLES = V1_TABLES | {'raw_observations', 'snapshots', 'snapshot_facts', 'run_snapshots'}
CURRENT_TABLES = frozenset(TABLE_COLUMNS)
EXPECTED_TABLE_SQL = {
    'raw': RAW_DDL, 'facts': FACTS_DDL, 'filings': FILINGS_DDL, 'runs': RUNS_DDL, 'reviews': REVIEWS_DDL,
    'raw_observations': RAW_OBSERVATIONS_DDL, 'snapshots': SNAPSHOTS_DDL,
    'snapshot_facts': SNAPSHOT_FACTS_DDL, 'run_snapshots': RUN_SNAPSHOTS_DDL,
    'workflows': WORKFLOWS_DDL, 'workflow_stages': WORKFLOW_STAGES_DDL, 'artifacts': ARTIFACTS_DDL,
}
# Expected foreign keys as returned by PRAGMA foreign_key_list:
# (referenced_table, from_column, to_column, on_update, on_delete, match)
EXPECTED_FOREIGN_KEYS = {
    'raw': (),
    'facts': (('raw', 'raw_id', 'id', 'NO ACTION', 'NO ACTION', 'NONE'),),
    'filings': (('raw', 'raw_id', 'id', 'NO ACTION', 'NO ACTION', 'NONE'),),
    'runs': (),
    'reviews': (),
    'raw_observations': (('raw', 'raw_id', 'id', 'NO ACTION', 'NO ACTION', 'NONE'),),
    'snapshots': (),
    'snapshot_facts': (('facts', 'fact_id', 'id', 'NO ACTION', 'NO ACTION', 'NONE'),
                       ('snapshots', 'snapshot_id', 'snapshot_id', 'NO ACTION', 'NO ACTION', 'NONE')),
    'run_snapshots': (('snapshots', 'snapshot_id', 'snapshot_id', 'NO ACTION', 'NO ACTION', 'NONE'),
                      ('runs', 'run_id', 'id', 'NO ACTION', 'NO ACTION', 'NONE')),
    'workflows': (),
    'workflow_stages': (('workflows', 'workflow_id', 'id', 'NO ACTION', 'NO ACTION', 'NONE'),),
    'artifacts': (),
}
EXPECTED_INDEX_NAME = 'fact_lookup'
EXPECTED_INDEX_TABLE = 'facts'
EXPECTED_INDEX_COLUMNS = ('symbol', 'metric', 'period', 'published')
EXPECTED_UNIQUE_COLUMNS = {'workflows': (('idempotency_key',),)}


def create_current_schema(conn):
    """Initialize a verified blank database to the current schema version."""
    for statement in (RAW_DDL, FACTS_DDL, FACT_LOOKUP_DDL, FILINGS_DDL, RUNS_DDL, REVIEWS_DDL,
                      RAW_OBSERVATIONS_DDL, SNAPSHOTS_DDL, SNAPSHOT_FACTS_DDL, RUN_SNAPSHOTS_DDL,
                      WORKFLOWS_DDL, WORKFLOW_STAGES_DDL, ARTIFACTS_DDL):
        conn.execute(statement)
    conn.execute(f'PRAGMA user_version = {CURRENT_SCHEMA_VERSION}')


def _quote_name(name):
    return '"' + str(name).replace('"', '""') + '"'


def _all_objects(conn):
    rows = conn.execute(
        "SELECT type, name, tbl_name FROM sqlite_master WHERE substr(lower(name), 1, 7) <> 'sqlite_' ORDER BY type, name").fetchall()
    return [(str(row[0]), str(row[1]), str(row[2])) for row in rows]


def read_schema_objects(conn):
    tables = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND substr(lower(name), 1, 7) <> 'sqlite_' ORDER BY name")]
    indexes = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND substr(lower(name), 1, 7) <> 'sqlite_' ORDER BY name")]
    columns = {}
    for table in tables:
        columns[table] = tuple(
            (row[1], str(row[2] or '').upper(), int(row[3]), int(row[5]))
            for row in conn.execute(f'PRAGMA table_info({_quote_name(table)})'))
    return tables, indexes, columns


def _column_problems(tables, columns):
    problems = []
    for table in tables:
        expected = TABLE_COLUMNS.get(table)
        if expected is None:
            problems.append('unexpected table: ' + table)
        elif columns.get(table) != expected:
            got = [c[0] for c in columns.get(table, ())]
            want = [c[0] for c in expected]
            problems.append(f'table columns mismatch: {table}: got={got} expected={want}')
    return problems


def _column_anomaly_problems(conn, tables):
    """Reject hidden/generated columns or column defaults outside the known schema."""
    problems = []
    for table in tables:
        for row in conn.execute(f'PRAGMA table_xinfo({_quote_name(table)})'):
            name = row[1]
            default = row[4]
            hidden = int(row[6])
            if default is not None:
                problems.append(f'unexpected column default: {table}.{name}={default!r}')
            if hidden != 0:
                problems.append(f'hidden or generated column not supported: {table}.{name}')
    return problems


def _foreign_key_signature(conn, table):
    rows = conn.execute(f'PRAGMA foreign_key_list({_quote_name(table)})').fetchall()
    rows = sorted(rows, key=lambda r: (int(r[0]), int(r[1])))
    return tuple((str(r[2]), str(r[3]), str(r[4]), str(r[5]).upper(), str(r[6]).upper(), str(r[7]).upper())
                 for r in rows)


def _foreign_key_problems(conn, tables):
    problems = []
    for table in tables:
        if table not in EXPECTED_FOREIGN_KEYS:
            continue
        expected = EXPECTED_FOREIGN_KEYS[table]
        got = _foreign_key_signature(conn, table)
        if got != expected:
            problems.append(f'foreign key definition mismatch: {table}: got={got} expected={expected}')
    return problems


def _normalize_sql(sql):
    text = str(sql or '').lower()
    text = re.sub(r'\s+', ' ', text).strip().rstrip(';')
    text = re.sub(r'\s*([(),])\s*', r'\1', text)
    return text


def _sql_problems(conn, tables):
    """Compare catalog SQL with the exact expected DDL.

    PRAGMA-based inspection cannot see CHECK, UNIQUE, COLLATE, ON CONFLICT or
    DEFERRABLE attributes; normalized sqlite_master SQL closes that gap.
    SQLite strips IF NOT EXISTS and outer whitespace when storing schema SQL.
    """
    problems = []
    stored = {str(name): sql for name, sql in conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table' AND substr(lower(name), 1, 7) <> 'sqlite_'")}
    for table in tables:
        expected = EXPECTED_TABLE_SQL.get(table)
        if expected is None:
            continue
        if table in stored and _normalize_sql(stored[table]) != _normalize_sql(expected):
            problems.append(f'table SQL definition mismatch (constraints/attributes): {table}')
    for name, sql in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='index' AND name=?", (EXPECTED_INDEX_NAME,)):
        if _normalize_sql(sql) != _normalize_sql(FACT_LOOKUP_DDL):
            problems.append(f'index SQL definition mismatch: {EXPECTED_INDEX_NAME}')
    return problems


def _index_problems(conn, tables, require_fact_lookup):
    problems = []
    found_fact_lookup = False
    expected_xinfo = [(name, 0, 'binary') for name in EXPECTED_INDEX_COLUMNS]
    for table in tables:
        rows = conn.execute(f'PRAGMA index_list({_quote_name(table)})').fetchall()
        pk_autoindexes = 0
        for row in rows:
            name = str(row[1])
            unique = int(row[2])
            origin = str(row[3])
            partial = int(row[4]) if len(row) > 4 else 0
            if origin == 'pk':
                pk_autoindexes += 1
                if unique != 1 or not name.startswith('sqlite_autoindex_'):
                    problems.append(f'unexpected primary-key index metadata: {table}.{name}')
                if partial != 0:
                    problems.append(f'partial primary-key index not allowed: {table}.{name}')
                continue
            if name == EXPECTED_INDEX_NAME and table == EXPECTED_INDEX_TABLE:
                found_fact_lookup = True
                if origin != 'c':
                    problems.append(f'index {EXPECTED_INDEX_NAME} origin must be {origin} expected c')
                if unique != 0:
                    problems.append(f'index {EXPECTED_INDEX_NAME} must not be unique')
                if partial != 0:
                    problems.append(f'index {EXPECTED_INDEX_NAME} must not be partial')
                xinfo = conn.execute(f'PRAGMA index_xinfo({_quote_name(EXPECTED_INDEX_NAME)})').fetchall()
                key_cols = sorted([r for r in xinfo if int(r[5]) == 1], key=lambda r: int(r[0]))
                got = [(r[2] if r[2] is not None else '<expression>', int(r[3]), str(r[4]).lower()) for r in key_cols]
                if got != expected_xinfo:
                    problems.append(f'index {EXPECTED_INDEX_NAME} fields/direction/collation mismatch: got={got} expected={expected_xinfo}')
                continue
            if origin == 'u' and unique == 1 and partial == 0 and name.startswith('sqlite_autoindex_'):
                allowed = EXPECTED_UNIQUE_COLUMNS.get(table, ())
                xinfo = conn.execute(f'PRAGMA index_xinfo({_quote_name(name)})').fetchall()
                cols = tuple(r[2] for r in sorted([x for x in xinfo if int(x[5]) == 1], key=lambda x: int(x[0])))
                if cols in allowed:
                    continue
            # Any other user index, unique-constraint autoindex (origin u), or index on wrong table.
            problems.append(f'unexpected index: {name} on {table} (origin={origin}, unique={unique})')
        if pk_autoindexes > 1:
            problems.append(f'multiple primary-key autoindexes: {table}')
    if require_fact_lookup and not found_fact_lookup:
        problems.append('missing index: ' + EXPECTED_INDEX_NAME)
    return problems


def _object_problems(objects):
    problems = []
    for typ, name, tbl_name in objects:
        if typ in ('view', 'trigger'):
            problems.append(f'unexpected schema object: {typ} {name}')
        elif typ not in ('table', 'index'):
            problems.append(f'unexpected schema object type: {typ} {name}')
    return problems


def _validate_schema(conn, tables, columns, expected_tables, require_fact_lookup=True):
    problems = []
    if set(tables) != set(expected_tables):
        missing = sorted(set(expected_tables) - set(tables))
        extra = sorted(set(tables) - set(expected_tables))
        problems.append(f'table set mismatch: missing={missing} unexpected={extra}')
    problems.extend(_column_problems(tables, columns))
    problems.extend(_column_anomaly_problems(conn, tables))
    problems.extend(_foreign_key_problems(conn, tables))
    problems.extend(_sql_problems(conn, tables))
    problems.extend(_index_problems(conn, tables, require_fact_lookup=require_fact_lookup))
    problems.extend(_object_problems(_all_objects(conn)))
    return problems


def classify_connection(conn):
    """Classify a SQLite connection without modifying it.

    States: blank, legacy_v0, legacy_v1, legacy_v2, current_v3, future, unknown.
    Older databases are supported for reading but require explicit migration.
    """
    version = int(conn.execute('PRAGMA user_version').fetchone()[0])
    tables, indexes, columns = read_schema_objects(conn)
    objects = _all_objects(conn)
    problems = []
    if version == CURRENT_SCHEMA_VERSION:
        problems = _validate_schema(conn, tables, columns, CURRENT_TABLES, require_fact_lookup=True)
        if not problems:
            state, supported, migration_required = 'current_v3', True, False
        else:
            state, supported, migration_required = 'unknown', False, False
    elif version == 2:
        problems = _validate_schema(conn, tables, columns, V2_TABLES, require_fact_lookup=True)
        if not problems:
            state, supported, migration_required = 'legacy_v2', True, True
        else:
            state, supported, migration_required = 'unknown', False, False
    elif version == 1:
        problems = _validate_schema(conn, tables, columns, V1_TABLES, require_fact_lookup=True)
        if not problems:
            state, supported, migration_required = 'legacy_v1', True, True
        else:
            state, supported, migration_required = 'unknown', False, False
    elif version == LEGACY_SCHEMA_VERSION:
        if not objects and not tables:
            state, supported, migration_required = 'blank', True, True
        else:
            if not tables:
                problems.append(f'no tables but unexpected schema objects: {objects}')
            elif not (set(REQUIRED_TABLES) <= set(tables) <= set(LEGACY_ALLOWED_TABLES)):
                problems.append(f'table set is not a known legacy schema: tables={tables}')
            problems.extend(_column_problems(tables, columns))
            problems.extend(_column_anomaly_problems(conn, tables))
            problems.extend(_foreign_key_problems(conn, tables))
            problems.extend(_sql_problems(conn, tables))
            problems.extend(_index_problems(conn, tables, require_fact_lookup=False))
            problems.extend(_object_problems(objects))
            if not problems:
                state, supported, migration_required = 'legacy_v0', True, True
            else:
                state, supported, migration_required = 'unknown', False, False
    elif version > CURRENT_SCHEMA_VERSION:
        state, supported, migration_required = 'future', False, False
        problems.append(f'database schema version {version} is newer than supported version {CURRENT_SCHEMA_VERSION}')
    else:
        state, supported, migration_required = 'unknown', False, False
        problems.append(f'unsupported schema user_version: {version}')
    return {
        'state': state,
        'user_version': version,
        'schema_version': version,
        'current_schema_version': CURRENT_SCHEMA_VERSION,
        'supported': supported,
        'migration_required': migration_required,
        'tables': tables,
        'indexes': indexes,
        'problems': problems,
    }
