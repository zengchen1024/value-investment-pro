# Value Investing Pro

**Data-driven research engine | Code first, AI for business judgment**

The core software lives in the installable Python package `src/vip/` (V3.0.0 engine semantics preserved during the V4 engineering baseline). The separately installable Skill lives in `skills/value-investing-pro/` and holds investment methodology, tool selection and AI business guidance. Existing `scripts/` files are thin compatibility wrappers that call the same package; there is no second copy of business logic. Back up prior versions and research directories; do not overwrite investment history.

## 1. Install

Requirements: Python 3.10+; core uses the standard library only. Optional PDF text extraction requires `pypdf` (`pypdf>=5,<8`).

From the repository root:

```bash
python -m pip install -e .            # editable development install
# or: python -m pip install .
python -m pip install -e ".[pdf]"      # optional PDF text extraction
```

This provides the unified `vip` command and the standalone `vip-mcp` stdio server entry point (`python -m vip` and `python -m vip.mcp_server` are equivalent). Install the Skill separately by copying `skills/value-investing-pro/` into `~/.claude/skills/` (Windows `%USERPROFILE%\.claude\skills\`) or project `.claude/skills/`. Move older same-name Skills outside search directories. For WorkBuddy, import the standalone `value-investing-pro-workbuddy-skill.zip` (flat `SKILL.md` root) using its installed version's supported local Skill mechanism; see `docs/WorkBuddy-INSTALL.md`. Platform integrations have not been tested in the development environment.

Compatibility: the previous entry points `scripts/vip.py`, `scripts/run.py`, `scripts/build_case.py`, `scripts/mcp_server.py`, `scripts/demo_v3.py` and `scripts/legacy_run.py` remain as thin wrappers and dispatch to the installed package, so existing command lines keep working after installation. They do not modify `sys.path`.

```bash
vip doctor
vip demo
python scripts/run_tests.py        # repeatable offline test entry
# or: python -m unittest discover -s tests -v
```

The package install directory and user data directory are separate. No mandatory paid API is required; network access and site permissions are required for live providers. Never use a proxy or workaround to bypass access restrictions.

## 2. Configuration, data paths, logging and doctor

- Data and configuration default to `~/.value-investing-pro/` and are never stored inside the package or Skill directory.
- Database default: `~/.value-investing-pro/research.sqlite3` (compatible with previous releases). Configuration precedence for every value is: **explicit CLI argument > environment variable > local config file > default**.
  - Database: `--db PATH` > `VIP_DB` > `db_path` in config file > default above.
  - Log level: `--log-level` > `VIP_LOG_LEVEL` > `log_level` in config file > `INFO`.
  - Config file path: `--config PATH` > `VIP_CONFIG` > `~/.value-investing-pro/config.json`. The JSON object supports `db_path` and `log_level`; relative `db_path` is resolved against the config file directory. Unknown keys are rejected.
- Secrets such as `TUSHARE_TOKEN` are read from local environment variables only; they are never stored in config, committed to Git, printed to outputs or written to logs.
- Logs are written to stderr only. stdout is reserved for CLI JSON output and MCP JSON-RPC frames.
- `vip doctor` (offline) never opens or creates the formal/configured database. `vip doctor --online` always uses a temporary database that is removed afterwards, reports per-endpoint status and error details, returns a **non-zero exit code** if any required data source fails, and marks an unconfigured optional provider (Tushare) as `UNVERIFIED`.

## 3. Database lifecycle management (`vip db`)

Database lifecycle commands are intended for the human operator and are **not exposed through MCP**; the research agent must not run `migrate`/`restore` or other destructive database commands without explicit user authorization. All lifecycle commands resolve the database with the same configuration priority (`--db` > `VIP_DB` > config `db_path` > default; `--db`/`--config` may also follow `vip db ...`).

Schema versions use `PRAGMA user_version`: current schema version is `3`; known older databases have version `2`, `1` or `0`. A new/blank database is initialized to version `3`. Schema v2 adds `raw_observations` (first/last retrieval time + quality), `snapshots`, `snapshot_facts` (exact persisted fact IDs) and `run_snapshots` (run → snapshot binding). Schema v3 adds `workflows`, append-only `workflow_stages` attempts and content-addressed `artifacts` for resumable research, downstream invalidation and report/audit hashing. Known older v0/v1/v2 databases remain readable/writable under the compatibility persistence code without automatic migration and are upgraded only by an explicit `vip db migrate` (chain `0 -> 1 -> 2 -> 3`, `1 -> 2 -> 3` or `2 -> 3`). Unknown schemas (extra/mismatched tables or columns) and databases newer than the software supports are refused without modification — structural incompatibility is never hidden by `CREATE TABLE IF NOT EXISTS`.

```bash
vip --db /path/research.sqlite3 db status            # read-only state/version/table report
vip --db /path/research.sqlite3 db check             # read-only integrity, schema and record-hash check
vip --db /path/research.sqlite3 db backup --out /path/backups/research.sqlite
vip --db /path/research.sqlite3 db migrate --dry-run # read-only migration plan
vip --db /path/research.sqlite3 db migrate           # verified auto-backup, then transactional 0 -> 1 -> 2 -> 3 (or shorter legacy chains)
vip db restore /path/backups/research.sqlite --out /path/restored.sqlite
```

- `status` and `check` never modify the inspected database; `migrate --dry-run` only reads it.
- Backups use SQLite's online backup API (never a naive copy of a live file). A manifest JSON (`<backup>.manifest.json`) records `schema_version`, `package_version`, created time, size, SHA-256, integrity check result and table counts. Backups and manifests refuse to overwrite existing files.
- `db migrate` requires a verified backup before any schema change: for a legacy database it creates one automatically (or at `--backup-out PATH`) before the single migration transaction. Migration is transactional and rolls back completely on failure; repeated runs are safe no-ops once current.
- `db restore` validates the manifest, backup SHA-256/size, SQLite integrity and schema compatibility, and writes only to a new path; it refuses to overwrite an existing database.
- Exit codes: `0` success/current/supported; `1` unsupported/refused/failed/check failure; `2` CLI/config error. `status` and `check` are read-only and do not create a missing database.
- Full migration, backup/restore and rollback procedures and manifest fields are documented in `docs/v4/DB-MIGRATION.md`.

## 4. Local MCP (optional but recommended)

Both CLI and MCP dispatch through the same `src/vip/v3/tools.py` registry. The local stdio server needs no extra MCP package. It supports handshake-era MCP versions through 2025-11-25, not the 2026 stateless protocol. A subprocess protocol test passed; Claude Code / WorkBuddy host-level compatibility must be checked on your machine. If MCP fails, use the CLI, not made-up tool outputs.

After installing the package, register the standalone entry point:

```bash
claude mcp add --transport stdio --scope user value-investing-pro -- vip-mcp
claude mcp list
```

`python -m vip.mcp_server` and the compatibility wrapper `python scripts/mcp_server.py` are equivalent. The server accepts optional `--db`, `--config` and `--log-level` arguments and otherwise uses the same environment/config resolution as the CLI.

Windows PowerShell example:

```powershell
$python = (Get-Command python).Source
claude mcp add --transport stdio --scope user value-investing-pro -- $python -m vip.mcp_server
claude mcp list
```

If your client accepts an MCP JSON server configuration, adapt `examples/mcp_config.template.json` or the WorkBuddy example `examples/workbuddy_mcp_config.json` (do not include API credentials). Restart/reconnect as required. Check the available tool list (42 tools) and call `run_portfolio_stress` with `{ "weight": 0.4, "declines": [0.7] }`; result should show direct loss 0.28. WorkBuddy: follow `docs/WorkBuddy-INSTALL.md`; only use a stdio server if the installed version exposes compatible MCP configuration, otherwise invoke CLI commands. Do not set unrestricted permission modes to make this run.

Optional `TUSHARE_TOKEN` must be supplied locally via environment; never paste it in prompts, JSON args, reports or archives. Tushare requires account permissions; not mandatory.

## 5. First real run: CATL

```bash
vip call collect_company examples/collect_catl.json
vip call download_recent_reports examples/download_catl.json
vip call get_snapshot examples/snapshot_catl.json
vip call calculate_financial_metrics examples/snapshot_catl.json
```

Examples freeze 2026-12-18 as the information cutoff for comparison with V2.0; change dates intentionally for new research. For normal use, launch Claude Code and request `/value-investing-pro` with company, cutoff, actual holdings and risk policy. Let the model collect missing source documents, inspect primary row candidates, explain business and segment assumptions and run the four-scenario engine. The case must use archive-derived IDs and prices. Save `case.json`, results, DB, raw PDFs where useful, source/economic review findings, test logs, decisions and model/service version. Do not let the model self-certify the human review; DEFER is expected when actual/semantic review, alternatives or user risk is unresolved.

Persistent one-command research: `vip --db /path/to/research.sqlite3 research start REQUEST.json` runs the resumable workflow (`collect→normalize→snapshot→historical_metrics→NEEDS_AI→forecast→valuation→mathematical_audit→NEEDS_REVIEW→opportunity_risk→decision→report→archive`), pausing at structured AI handoff (`NEEDS_AI`), separate human review (`NEEDS_REVIEW`) or required adversarial review (`NEEDS_ADVERSARIAL_REVIEW`) as needed. Explicit `research_mode` distinguishes `ordinary_research` (`ordinary`; single-pass conditional research, no positive-action certification), `deep_research` (`deep`; requires a current valid adversarial review, no human review claimed) and `formal_action_review` (`formal`; rejects `allow_unreviewed:true`, requires local human `register-review` plus current valid adversarial review plus all deterministic gates before `BUY_REVIEW`/positive-action certification). Omitting mode preserves legacy behavior. Use `vip workflow status|resume|verify|report|verify-report WORKFLOW_ID`, `vip workflow submit-assumptions WORKFLOW_ID FILE` (or wrapper `{"case":...}`), and `vip call ...` / MCP workflow/adversarial/report tools. Reports program-generate fields, Chinese tables/labels, Chinese display units (亿元/亿股/元/股/% with two display decimals), Markdown and a manifest; internal values, calculation precision and strict manifest verification (including `unit` and `display_unit`) are preserved. Verification detects tampered numbers/units/fields/tables or hashes. AI narrative uses `{{field:<id>}}` placeholders; copied key financial amounts and forged gate/human-review fields are rejected. Missing, stale or unresolved-major adversarial reviews are explicitly disclosed and block positive-action certification. Same-database concurrent workflow writes (`start`/`resume`/handoff/review updates) are rejected with a clear busy error by a simple exclusive sidecar lock; retry after the active operation finishes. See `docs/WorkBuddy-INSTALL.md`, `skills/value-investing-pro/references/workflow-and-report.md` and `docs/v4/status/P3-CORRECTIONS-REPORT.md`.

Use `vip tools` for complete tool input schemas. `vip run /path/to/case.json --db /path/to/research.sqlite3` invokes the V3 pipeline; `--alternative-run-id ID` may be repeated (the legacy `python scripts/run.py` wrapper accepts the same options). Do not call `legacy_run.py` for decisions. See `skills/value-investing-pro/references/v3-case-and-review.md` and `skills/value-investing-pro/references/v3-data-pipeline.md` for exact schema, audit and data collection behavior. Examples contain synthetic numbers; never import them into a real investment database.

Case scaffold building (`vip build-case`): in standard research mode it uses the resolved database path (`--db` > `VIP_DB` > config `db_path` > default) to bind archived evidence and price, for example `vip build-case SPEC.json --out CASE.json --config research-config.json`. Use `--offline` for a pure offline build that opens no database and ignores database configuration. The legacy wrapper `python scripts/build_case.py` preserves its original behavior: without `--db` it builds offline and does not silently start using `VIP_DB`/config/default databases; with `--db` it binds the given archive.

### Version semantics

Different identifiers are kept distinct and are not forced to match:

| Identifier | Current value | Meaning |
|---|---|---|
| Package version (`vip.__version__`, `PACKAGE_VERSION`, `pyproject.toml`) | `4.0.0.dev0` | Installed software version; reported by `vip doctor` as `package_version` and by MCP `serverInfo.version`. |
| API version (`vip.API_VERSION`) | `3.0.0` | Stable research result / tool response contract version; retained as `version` in run results, doctor and error payloads for backward compatibility with saved V3 runs. |
| Model version (`vip.MODEL_VERSION`) | `2.1.0` | Compatibility identifier for the unified four-scenario forecast/valuation contract; deterministic P2 formula/policy versions are recorded in each forecast result (`model_formula_version='vip-model-2-p2-1'`, `nwc-map-1`, `cash-policy-1`, `buyback-policy-1`, `valuation-policy-1`, `financing-policy-1`). |
| MCP protocol version | negotiated per handshake, supported `2024-11-05` … `2025-11-25` | JSON-RPC MCP protocol level negotiated in `initialize`; independent of package version. |
| Database schema version (`PRAGMA user_version`) | current `3`; known older `2`/`1`/`0` recognized | SQLite schema lifecycle version; managed by `src/vip/schema.py` / `src/vip/database.py` and `vip db` commands. Older v0/v1/v2 schemas are readable/writable and upgraded only by explicit `vip db migrate`; v2 adds observation times, persisted snapshots/fact IDs and run-snapshot binding; v3 adds persistent workflows/stage attempts/content-addressed artifacts. |

The previously hardcoded MCP `serverInfo.version` of `3.0.0` was an inherited implementation version, not a protocol contract (the protocol version is negotiated separately); it now reports the package version. `vip doctor` exposes `version` (API), `package_version` and `model_version`.

The offline demo (`vip demo`) is synthetic and must return DEFER. `tests/ONLINE-CHECK.json` records both the original sandbox DNS failures and historical local-network checks; endpoints can change, so repeat `vip doctor --online` locally before trusting any provider. Passing offline tests does not prove live endpoint availability. A network failure must remain a failure, not synthetic success.

## 6. Development

- Package layout: `src/vip/` (`engine.py`, `analytics.py`, `validate.py`, `audit.py`, `legacy_run.py`, `build_case.py`, `demo_v3.py`, `cli.py`, `config.py`, `doctor.py`, `logging_setup.py`, `mcp_server.py`, `schema.py`, `database.py`, `v3/`); tests in `tests/`; Skill in `skills/value-investing-pro/`; V4 engineering docs in `docs/v4/`.
- Repeatable offline test entry: `python scripts/run_tests.py` (runs `unittest discover -s tests -v` without live network calls; deterministic offline suite). Live provider checks are separate (`vip doctor --online`) and are not part of the offline suite or CI, so external network failures cannot distort offline results.
- Optional PDF dependency: without `pypdf`, `test_pdf_parser_real_blank` is explicitly reported as skipped; with `pip install -e ".[pdf]"` it executes and passes. Both executions and skips are recorded in `docs/v4/status/P0-03-*` logs.
- Python support: `requires-python = ">=3.10"`. The local P0-03 environment only provided Python 3.14.4; Python 3.10 could not be executed locally and is explicitly recorded as unverified locally. `.github/workflows/ci.yml` runs the offline suite on Python 3.10 and 3.14, plus a separate `pdf` optional job on 3.14 (workflow file added; not executed in this offline environment). The PDF job uses only the optional package; no live provider calls run in CI.
- Temporary databases are used by tests, `vip db` drills and the demo; never point tests at personal research databases. `.gitignore` excludes local databases and WAL/SHM/journal sidecars, backups, archives, secrets (`.env`, keys), swap files and raw PDFs from Git; existing test fixtures remain tracked.
- Legacy V2.1 normalization notes remain in `skills/value-investing-pro/references/evidence-and-schema.md` for regression context only; they do not authorize V3 gates.
- Development rules: see `CLAUDE.md` and `docs/v4/08-AGENT-RULES.md`. Do not push, migrate or delete user databases, or change financial models without an approved task/ADR.

## 7. Implemented and tested locally

- Fixed-host HTTP adapters: CNINFO index/PDF; Eastmoney detailed three-statement fields (including share count and minority equity) and raw daily prices; Tencent unadjusted daily-close fallback with disclosed source when the Eastmoney quote host fails; optional Tushare second-source and daily valuation history; explicit-unit local imports.
- SQLite raw snapshots with separate first/latest retrieval timestamps and persisted formal research snapshots (exact fact IDs, run binding), raw value/units, dates, source locations and hashes; deterministic reparse, same-date and cross-provider discrepancy detection, disclosure-date filtering, quarterly/TTM, semantic accounting-scope checks for margins/base data, FCF and tight balance checks, missing-value/anomaly records and P2 financial-field extraction (missing fields remain UNKNOWN).
- Original PDF candidate discovery and numeric match linked to official index and hash; semantic validity remains separately reviewed. No fabricated review flags.
- Unified four-scenario forecast extended through P2: non-operating cash realization and dynamic reserves/NWC policy (F-01/F-02/F-05), mutually exclusive exit valuation and dynamic repurchases (F-03/F-04), terminal convergence diagnostics, financing constraints and stress invariants (F-06/F-07), timing/bridge attribution (F-08), explicit model-applicability and falsification/economic-review contract (P2-04); P2 corrections add structured `company_type`/`operating_status` gate with UNKNOWN for arbitrary/negated text, negative EBIT margin with structured `SURVIVAL_RISK` instead of fabricated valuation for liquidity/financing/terminal failures, `combined_stress` sensitivity composition, separate EPS weighted-average vs dividend shares with `dividend_timing`, and strict baseline/derived/forecast provenance binding (all 21 forecast variables, `fact_index` value checks); independent Decimal statement reconstruction and second-path arithmetic audit (`reconstruct` + `audit_model`) verify policies, statements, valuation, exit bridge, warnings, IRR and key sets; see `docs/v4/status/P2-STAGE-REPORT.md`.
- Candidate run archive and actual recomputation for opportunity comparison; current universe, local accounting screen, historical valuation percentile (optional data), research-only walk-forward simulator and archive-derived simple score.
- Incremental archive reuse for repeated requests with explicit `refresh`/`offline` modes via CLI (`vip call ... --refresh|--offline`) and MCP tool arguments, and disclosed price-source fallback, deterministic snapshot IDs/revision history, formula-versioned metrics with missing-value/anomaly records. P1 live acceptance records three non-financial companies (300750.SZ, 600519.SH, 000333.SZ) in `docs/v4/status/P1-*-acceptance.json`/`P1-01-real-data-acceptance.json`; PDF numeric matches are vendor-fact bound and never semantic certification.
- P3 persistent research workflow: schema v3 workflows/stage attempts/content-addressed artifacts with frozen snapshots, explicit dependency invalidation, idempotent replay, pause/resume, crash pointer recovery and integrity checks (P3-01). P3-02 adds program-generated report data/Markdown/manifest with recomputation-based tamper verification, structured AI assumption handoff, independent adversarial AI review/response/re-review bound to case/bundle/result/evaluation/decision hashes with automatic stale invalidation and unauthenticated-identity limits, value-investing lens research questions without mechanical scores, CLI/MCP shared services and a thin one-command Skill. P3 corrections add adversarial-validity/unresolved-major positive-action gate, ordinary/deep/formal research modes, Chinese display formatting with unchanged internal precision and `display_unit` manifest checks, and non-blocking exclusive concurrency rejection for workflow mutations. Three-company live workflow validation (CATL end-to-end plus Moutai/Midea generality, illustrative assumptions only, missing `eps_basis_shares` remains UNKNOWN, DEFER) is recorded in `docs/v4/status/P3-live-validation.json` and `P3-CATL-end-to-end-report.md`; it predates the Chinese display polish and was not rerun.
- Local MCP/CLI with 42 registered tools, subprocess handshake/list/call test, offline demo, tests and live smoke check log. All financial decisions are review actions, never automated orders.

## 8. Scope and limitations

This is a usable local **V3.0 engineering baseline** under V4 incremental development, not a certified live investment platform. CNINFO and Eastmoney smoke checks passed on 2026-12-19 from a local network (see `tests/ONLINE-CHECK.json`), but endpoints and schemas can change (the Eastmoney price endpoint failed in the P0-01 baseline run) and optional authenticated Tushare remains unverified, so recheck locally. No H-share, US-share or Beijing-exchange data adapter, no full-market database download, AkShare/BaoStock/Lixinger adapter, automatic OCR/table semantic extraction, authenticated historical vintage/delisting dataset or real strategy backtest is bundled. Screening covers the supplied/archived universe only; backtest requires genuine historical universes/total returns. Optional Tushare may require points or paid permission. No autonomous background scheduling or automatic trades.

Source hashes and reparse establish byte/field consistency, not that a provider is truthful or a PDF column was selected correctly. Human review is a separate local attestation, not cryptographic proof of identity. Model inputs/forecasts and economic judgments still need independent evidence. The simplified non-financial enterprise model supports year-end and explicit <=31-day approximation, not arbitrary exact-date discounting or bankruptcy/bank/insurance accounting; `model_applicability` requires structured `company_type` + `operating_status`, blocks recognized financial/restructuring descriptions, and marks arbitrary, negated, missing or placeholder declarations UNKNOWN; non-viable liquidity/financing/terminal paths return structured survival risk with no valuation. Economic review PASS requires explicit applicable declaration, falsification conditions, complete provenance and no missing actuals; reviews bind model/audit/data versions and legacy unbound reviews are explicitly invalidated. Workflow/report hashes detect tampering with stored artifacts and program fields, not source truth or reviewer identity; natural-language free numbers outside field placeholders are explicitly not auto-verified (spot-check retained). Adversarial AI reviews and local human review attestations cannot authenticate identity; independent adversarial review records the limitation and never substitutes for human `register-review`. Software tests are not financial validation or investment return evidence. Nothing here is personalized financial advice; no return is guaranteed.
