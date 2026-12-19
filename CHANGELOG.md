# 4.0.0.dev0 — P0-02 engineering baseline

- Added installable `src/vip/` package (`pyproject.toml`), `vip` CLI and `vip-mcp` stdio entry point; existing `scripts/` entry points are thin wrappers dispatching to the same package.
- Added unified configuration resolution (CLI > environment > local config file > default) with `VIP_DB`/default path compatibility, stderr-only logging and temporary-database doctor checks with per-provider status and non-zero exit on required-source failure.
- Moved the published Skill to `skills/value-investing-pro/` (methodology and references only); added root `CLAUDE.md` pointing to V4 rules; updated install/use/development docs. No financial model, valuation or decision logic changed.

# 4.0.0.dev0 — P0-02 follow-up fix

- `vip build-case` now passes the fully resolved configuration database path (CLI > environment > config file > default) and supports explicit `--offline`; legacy `scripts/build_case.py` keeps its no-`--db` offline behavior.
- Clarified version semantics: package `4.0.0.dev0`, API `3.0.0`, model `2.1.0`, negotiated MCP protocol versions, and SQLite schema version. MCP `serverInfo.version` now reports the package version.

# 3.0.0 — Code-first data and evidence upgrade

- Preserve available V2.1 core source and regression fixtures; route production run.py to V3 and isolate legacy V2 runner for tests.
- Implement fixed-source CNINFO, Eastmoney, optional Tushare, local explicit-unit imports; SQLite raw bytes/dates/hash/field provenance; reparse and conflict detection.
- Add PDF row candidates and official-index-bound numeric match, with semantic review explicitly unresolved; no automatic promotion of local imports or AI self-review flags.
- Derive source-bound actuals, retain model forecast, add independent Decimal financial rebuild, bind user-controlled review to case and archive digest, require recomputed stored alternative runs.
- Implement 29 local MCP/CLI tools, current universe and accounting screen, historical valuation diagnostic, research-only walk-forward simulator and archive score.
- Offline regression and subprocess MCP tests pass; live DNS errors preserved in tests/ONLINE-CHECK.json. Do not claim live compatibility, certified source truth or alpha.

# 2.1.0 — Reliability rebuild

- Rebuilt standalone Skill from actual V2.0 run outputs (original V2.0 source tree unavailable). Three-state policy, explicit units and date constraints, 10-year unified forecast and minority/terminal/financial audit rules.

# 4.0.0.dev0 — P0-03 database lifecycle baseline

- Added versioned SQLite schema lifecycle (`src/vip/schema.py`, `src/vip/database.py`): classifies blank/legacy v0/current v1/unknown/future schemas, initializes new databases to v1, keeps legacy v0 readable/writable, refuses unknown/future schemas, and provides transactional ordered migrations with rollback and automatic verified pre-migration backups.
- Added human-operator `vip db status|check|backup|migrate [--dry-run]|restore` commands (not exposed through MCP). Backup uses the SQLite online backup API and a manifest with schema/package version, timestamp, size, SHA-256, integrity result and table counts; restore validates and only writes to a new path.
- Updated `.gitignore`, added repeatable offline test entry `scripts/run_tests.py` and simple CI workflow (Python 3.10/3.14 offline + optional PDF job); documented migration/backup/restore in `docs/v4/DB-MIGRATION.md` and ADR-007.
