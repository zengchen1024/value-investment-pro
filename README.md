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

This provides the unified `vip` command and the standalone `vip-mcp` stdio server entry point (`python -m vip` and `python -m vip.mcp_server` are equivalent). Install the Skill separately by copying `skills/value-investing-pro/` into `~/.claude/skills/` (Windows `%USERPROFILE%\.claude\skills\`) or project `.claude/skills/`. Move older same-name Skills outside search directories. For WorkBuddy, import the complete `skills/value-investing-pro` folder using its installed version's supported local Skill mechanism. Platform integrations have not been tested in the development environment.

Compatibility: the previous entry points `scripts/vip.py`, `scripts/run.py`, `scripts/build_case.py`, `scripts/mcp_server.py`, `scripts/demo_v3.py` and `scripts/legacy_run.py` remain as thin wrappers and dispatch to the installed package, so existing command lines keep working after installation. They do not modify `sys.path`.

```bash
vip doctor
vip demo
python -m unittest discover -s tests -v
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

## 3. Local MCP (optional but recommended)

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

If your client accepts an MCP JSON server configuration, adapt `examples/mcp_config.template.json` (do not include API credentials). Restart/reconnect as required. Check the available tool list and call `run_portfolio_stress` with `{ "weight": 0.4, "declines": [0.7] }`; result should show direct loss 0.28. WorkBuddy: only use a stdio server if the installed version exposes compatible MCP configuration; otherwise invoke CLI commands. Do not set unrestricted permission modes to make this run.

Optional `TUSHARE_TOKEN` must be supplied locally via environment; never paste it in prompts, JSON args, reports or archives. Tushare requires account permissions; not mandatory.

## 4. First real run: CATL

```bash
vip call collect_company examples/collect_catl.json
vip call download_recent_reports examples/download_catl.json
vip call get_snapshot examples/snapshot_catl.json
vip call calculate_financial_metrics examples/snapshot_catl.json
```

Examples freeze 2026-12-18 as the information cutoff for comparison with V2.0; change dates intentionally for new research. For normal use, launch Claude Code and request `/value-investing-pro` with company, cutoff, actual holdings and risk policy. Let the model collect missing source documents, inspect primary row candidates, explain business and segment assumptions and run the four-scenario engine. The case must use archive-derived IDs and prices. Save `case.json`, results, DB, raw PDFs where useful, source/economic review findings, test logs, decisions and model/service version. Do not let the model self-certify the human review; DEFER is expected when actual/semantic review, alternatives or user risk is unresolved.

Use `vip tools` for complete tool input schemas. `vip run /path/to/case.json --db /path/to/research.sqlite3` invokes the V3 pipeline; `--alternative-run-id ID` may be repeated (the legacy `python scripts/run.py` wrapper accepts the same options). Do not call `legacy_run.py` for decisions. See `skills/value-investing-pro/references/v3-case-and-review.md` and `skills/value-investing-pro/references/v3-data-pipeline.md` for exact schema, audit and data collection behavior. Examples contain synthetic numbers; never import them into a real investment database.

Case scaffold building (`vip build-case`): in standard research mode it uses the resolved database path (`--db` > `VIP_DB` > config `db_path` > default) to bind archived evidence and price, for example `vip build-case SPEC.json --out CASE.json --config research-config.json`. Use `--offline` for a pure offline build that opens no database and ignores database configuration. The legacy wrapper `python scripts/build_case.py` preserves its original behavior: without `--db` it builds offline and does not silently start using `VIP_DB`/config/default databases; with `--db` it binds the given archive.

### Version semantics

Different identifiers are kept distinct and are not forced to match:

| Identifier | Current value | Meaning |
|---|---|---|
| Package version (`vip.__version__`, `PACKAGE_VERSION`, `pyproject.toml`) | `4.0.0.dev0` | Installed software version; reported by `vip doctor` as `package_version` and by MCP `serverInfo.version`. |
| API version (`vip.API_VERSION`) | `3.0.0` | Stable research result / tool response contract version; retained as `version` in run results, doctor and error payloads for backward compatibility with saved V3 runs. |
| Model version (`vip.MODEL_VERSION`) | `2.1.0` | Retained V2.1 unified four-scenario forecast/valuation model contract (not changed by packaging/database work). |
| MCP protocol version | negotiated per handshake, supported `2024-11-05` … `2025-11-25` | JSON-RPC MCP protocol level negotiated in `initialize`; independent of package version. |
| Database schema version (`PRAGMA user_version`) | P0-03 introduces `CURRENT_SCHEMA_VERSION = 1`; legacy databases are unversioned (`0`) | SQLite schema lifecycle version; managed by the P0-03 migration framework and `vip db` commands. |

The previously hardcoded MCP `serverInfo.version` of `3.0.0` was an inherited implementation version, not a protocol contract (the protocol version is negotiated separately); it now reports the package version. `vip doctor` exposes `version` (API), `package_version` and `model_version`.

The offline demo (`vip demo`) is synthetic and must return DEFER. `tests/ONLINE-CHECK.json` records both the original sandbox DNS failures and historical local-network checks; endpoints can change, so repeat `vip doctor --online` locally before trusting any provider. Passing offline tests does not prove live endpoint availability. A network failure must remain a failure, not synthetic success.

## 5. Development

- Package layout: `src/vip/` (`engine.py`, `analytics.py`, `validate.py`, `audit.py`, `legacy_run.py`, `build_case.py`, `demo_v3.py`, `cli.py`, `config.py`, `doctor.py`, `logging_setup.py`, `mcp_server.py`, `v3/`); tests in `tests/`; Skill in `skills/value-investing-pro/`; V4 engineering docs in `docs/v4/`.
- Run tests with `python -m unittest discover -s tests -v`. Without `pypdf` installed, the PDF-parser test is reported as skipped rather than passed. Temporary databases are used by tests and the demo; do not point tests at personal research databases.
- Legacy V2.1 normalization notes remain in `skills/value-investing-pro/references/evidence-and-schema.md` for regression context only; they do not authorize V3 gates.
- Development rules: see `CLAUDE.md` and `docs/v4/08-AGENT-RULES.md`. Do not push, migrate or delete user databases, or change financial models without an approved task/ADR.

## 6. Implemented and tested locally

- Fixed-host HTTP adapters: CNINFO index/PDF; Eastmoney three statement fields and raw daily prices; optional Tushare second-source and daily valuation history; explicit-unit local imports.
- SQLite raw snapshots, raw value/units, dates, source locations and hashes; deterministic reparse, same-date and cross-provider discrepancy detection, disclosure-date filtering, quarterly/TTM, margin, FCF and balance checks.
- Original PDF candidate discovery and numeric match linked to official index and hash; semantic validity remains separately reviewed. No fabricated review flags.
- Retained V2.1 unified annual forecast with 4 scenario flow, FCFF, investor returns, valuation, liquidity, equity bridge, terminal reinvestment and three-state risk; independent Decimal statement rebuild from assumptions.
- Candidate run archive and actual recomputation for opportunity comparison; current universe, local accounting screen, historical valuation percentile (optional data), research-only walk-forward simulator and archive-derived simple score.
- Local MCP/CLI with 29 registered tools, subprocess handshake/list/call test, offline demo, tests and live smoke check log. All financial decisions are review actions, never automated orders.

## 7. Scope and limitations

This is a usable local **V3.0 engineering baseline** under V4 incremental development, not a certified live investment platform. CNINFO and Eastmoney smoke checks passed on 2026-12-19 from a local network (see `tests/ONLINE-CHECK.json`), but endpoints and schemas can change (the Eastmoney price endpoint failed in the P0-01 baseline run) and optional authenticated Tushare remains unverified, so recheck locally. No H-share, US-share or Beijing-exchange data adapter, no full-market database download, AkShare/BaoStock/Lixinger adapter, automatic OCR/table semantic extraction, authenticated historical vintage/delisting dataset or real strategy backtest is bundled. Screening covers the supplied/archived universe only; backtest requires genuine historical universes/total returns. Optional Tushare may require points or paid permission. No autonomous background scheduling or automatic trades.

Source hashes and reparse establish byte/field consistency, not that a provider is truthful or a PDF column was selected correctly. Human review is a separate local attestation, not cryptographic proof of identity. Model inputs/forecasts and economic judgments still need independent evidence. The simplified non-financial enterprise model supports year-end and explicit <=31-day approximation, not arbitrary exact-date discounting or bankruptcy/bank/insurance accounting. Software tests are not financial validation or investment return evidence. Nothing here is personalized financial advice; no return is guaranteed.
