"""SQLite schema definitions and read-only schema classification.

Schema versions use ``PRAGMA user_version``:
- 0 (legacy): unversioned V3 schema created before P0-03; raw, facts, filings,
  runs required, reviews optional, exact column definitions.
- 1 (current): same tables with reviews guaranteed and the fact_lookup index
  guaranteed; created for new databases or reached by the 0 -> 1 migration.

Callers must validate the schema before writing. Structural mismatch is never
hidden behind CREATE TABLE IF NOT EXISTS.
"""
import sqlite3

CURRENT_SCHEMA_VERSION = 1
LEGACY_SCHEMA_VERSION = 0
SUPPORTED_SCHEMA_VERSIONS = (LEGACY_SCHEMA_VERSION, CURRENT_SCHEMA_VERSION)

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
}
REQUIRED_TABLES = ('raw', 'facts', 'filings', 'runs')
LEGACY_ALLOWED_TABLES = frozenset(REQUIRED_TABLES) | {'reviews'}
CURRENT_TABLES = frozenset(TABLE_COLUMNS)


def create_current_schema(conn):
    """Initialize a verified blank database to the current schema version."""
    for statement in (RAW_DDL, FACTS_DDL, FACT_LOOKUP_DDL, FILINGS_DDL, RUNS_DDL, REVIEWS_DDL):
        conn.execute(statement)
    conn.execute(f'PRAGMA user_version = {CURRENT_SCHEMA_VERSION}')


def _quote_name(name):
    return '"' + str(name).replace('"', '""') + '"'


def read_schema_objects(conn):
    tables = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    indexes = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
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


def classify_connection(conn):
    """Classify a SQLite connection without modifying it.

    Returns a dict with state in {blank, legacy_v0, current_v1, future, unknown},
    user_version (schema_version), supported, migration_required, tables,
    indexes and problems.
    """
    version = int(conn.execute('PRAGMA user_version').fetchone()[0])
    tables, indexes, columns = read_schema_objects(conn)
    problems = []
    if version == CURRENT_SCHEMA_VERSION:
        if set(tables) != set(CURRENT_TABLES):
            missing = sorted(set(CURRENT_TABLES) - set(tables))
            extra = sorted(set(tables) - set(CURRENT_TABLES))
            problems.append(f'table set mismatch: missing={missing} unexpected={extra}')
        problems.extend(_column_problems(tables, columns))
        if 'fact_lookup' not in indexes:
            problems.append('missing index: fact_lookup')
        state = 'current_v1' if not problems else 'unknown'
        supported = state == 'current_v1'
        migration_required = False
    elif version == LEGACY_SCHEMA_VERSION:
        if not tables:
            state, supported, migration_required = 'blank', True, True
        elif (set(REQUIRED_TABLES) <= set(tables) <= set(LEGACY_ALLOWED_TABLES)
              and not _column_problems(tables, columns)):
            state, supported, migration_required = 'legacy_v0', True, True
        else:
            if not (set(REQUIRED_TABLES) <= set(tables) <= set(LEGACY_ALLOWED_TABLES)):
                problems.append(f'table set is not a known legacy schema: tables={tables}')
            problems.extend(_column_problems(tables, columns))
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
