# Value Investing Pro V3.0.0

**Data-driven research engine | Code first, AI for business judgment**

V3.0 is an in-place extension of the available V2.1 source tree, preserving its core forecast, valuation and risk math and adding an executable data/ETL/SQLite layer, a separately rebuilt arithmetic audit, local MCP + CLI, screening and research-only backtesting. The original V2.0 source was not available when V2.1 was reconstructed. Back up prior versions and research directories; do not overwrite investment history.

## 1. Install

Keep the complete folder named `value-investing-pro` (from this repository or a release archive). Install the full folder into `~/.claude/skills/` (Windows `%USERPROFILE%\.claude\skills\`) or project `.claude/skills/`. Move older same-name Skills outside search directories. For WorkBuddy, import the complete folder using its installed version's supported local Skill mechanism. The platform integrations have not been tested in the development environment.

Python 3.10+; core uses standard library. PDF extraction requires optional `pypdf`: from the Skill folder run `python -m pip install -r requirements-pdf.txt`. No mandatory paid API, no Tushare token needed for free providers. Network access and site permissions required. Never use a proxy or other workaround to bypass access restrictions.

```bash
python -m unittest discover -s tests -v
python scripts/demo_v3.py
python scripts/vip.py doctor --online
```

The demo is synthetic and must return DEFER. `tests/RESULTS.txt` records the actual local tests; `tests/ONLINE-CHECK.json` records both the original sandbox DNS failures and a 2026-12-19 local-network check where `doctor --online` passed and CATL statements, a report PDF and a primary numeric match were fetched successfully. Endpoints can change, so repeat `doctor --online` locally before trusting any provider. Passing offline tests does not prove live endpoint availability. A network failure must remain a failure, not synthetic success.

## 2. Local MCP (optional but recommended)

Both CLI and MCP dispatch through the same `scripts/vip3/tools.py` registry. The local stdio server needs no extra MCP package. It supports handshake-era MCP versions through 2025-11-25, not the 2026 stateless protocol. A subprocess protocol test passed; Claude Code / WorkBuddy host-level compatibility must be checked on your machine. If MCP fails, use the CLI, not made-up tool outputs.

In a terminal, replace `/absolute/path/...` with the installed folder path and use an executable Python found by your host:

```bash
claude mcp add --transport stdio --scope user value-investing-pro -- python /absolute/path/value-investing-pro/scripts/mcp_server.py
claude mcp list
```

Windows PowerShell example:
```powershell
$skill = Join-Path $env:USERPROFILE '.claude\skills\value-investing-pro'
$python = (Get-Command python).Source
claude mcp add --transport stdio --scope user value-investing-pro -- $python (Join-Path $skill 'scripts\mcp_server.py')
claude mcp list
```

If your client accepts an MCP JSON server configuration, adapt `examples/mcp_config.template.json` (absolute paths; do not include API credentials). Restart/reconnect as required. Check the available tool list and call `run_portfolio_stress` with `{ "weight": 0.4, "declines": [0.7] }`; result should show direct loss 0.28. WorkBuddy: only use a stdio server if the installed version exposes compatible MCP configuration; otherwise invoke CLI commands. Do not set unrestricted permission modes to make this run.

Data path defaults to `~/.value-investing-pro/research.sqlite3`. Use environment `VIP_DB` for both CLI and MCP if you choose a different DB; configure before launch or in local server env. CLI flag `--db` overrides. Optional `TUSHARE_TOKEN` must be supplied locally via environment; never paste it in prompts, JSON args, reports or archives. Tushare requires account permissions; not mandatory.

## 3. First real run: CATL

```bash
python scripts/vip.py call collect_company examples/collect_catl.json
python scripts/vip.py call download_recent_reports examples/download_catl.json
python scripts/vip.py call get_snapshot examples/snapshot_catl.json
python scripts/vip.py call calculate_financial_metrics examples/snapshot_catl.json
```

Examples freeze 2026-12-18 as the information cutoff for comparison with V2.0; change dates intentionally for new research. For normal use, launch Claude Code and request `/value-investing-pro` with company, cutoff, actual holdings and risk policy. Let the model collect missing source documents, inspect primary row candidates, explain business and segment assumptions and run the four-scenario engine. The case must use archive-derived IDs and prices. Save `case.json`, results, DB, raw PDFs where useful, source/economic review findings, test logs, decisions and model/service version. Do not let the model self-certify the human review; DEFER is expected when actual/semantic review, alternatives or user risk is unresolved.

Use `python scripts/vip.py tools` for complete tool input schemas. `python scripts/run.py /path/to/case.json --db /path/to/research.sqlite3` invokes V3; `--alternative-run-id ID` may be repeated. Do not call `legacy_run.py` for decisions. See `references/v3-case-and-review.md` and `references/v3-data-pipeline.md` for exact schema, audit and data collection behavior. Examples contain synthetic numbers; never import them into a real investment database.

## 4. Implemented and tested locally

- Fixed-host HTTP adapters: CNINFO index/PDF; Eastmoney three statement fields and raw daily prices; optional Tushare second-source and daily valuation history; explicit-unit local imports.
- SQLite raw snapshots, raw value/units, dates, source locations and hashes; deterministic reparse, same-date and cross-provider discrepancy detection, disclosure-date filtering, quarterly/TTM, margin, FCF and balance checks.
- Original PDF candidate discovery and numeric match linked to official index and hash; semantic validity remains separately reviewed. No fabricated review flags.
- Retained V2.1 unified annual forecast with 4 scenario flow, FCFF, investor returns, valuation, liquidity, equity bridge, terminal reinvestment and three-state risk; new independent Decimal statement rebuild from assumptions.
- Candidate run archive and actual recomputation for opportunity comparison; current universe, local accounting screen, historical valuation percentile (optional data), research-only walk-forward simulator and archive-derived simple score.
- Local MCP/CLI with 29 registered tools, subprocess handshake/list/call test, offline demo, tests and live smoke check log. All financial decisions are review actions, never automated orders.
- Legacy V2.1 normalization notes remain in `references/evidence-and-schema.md` for regression context only; they do not authorize V3 gates.

## 5. Scope and limitations

This is a usable local **V3.0 engineering baseline**, not a certified live investment platform. CNINFO and Eastmoney smoke checks passed on 2026-12-19 from a local network (see `tests/ONLINE-CHECK.json`), but endpoints and schemas can change and optional authenticated Tushare remains unverified, so recheck locally. No H-share, US-share or Beijing-exchange data adapter, no full-market database download, AkShare/BaoStock/Lixinger adapter, automatic OCR/table semantic extraction, authenticated historical vintage/delisting dataset or real strategy backtest is bundled. Screening covers the supplied/archived universe only; backtest requires genuine historical universes/total returns. Optional Tushare may require points or paid permission. No autonomous background scheduling or automatic trades.

Source hashes and reparse establish byte/field consistency, not that a provider is truthful or a PDF column was selected correctly. Human review is a separate local attestation, not cryptographic proof of identity. Model inputs/forecasts and economic judgments still need independent evidence. The simplified non-financial enterprise model supports year-end and explicit <=31-day approximation, not arbitrary exact-date discounting or bankruptcy/bank/insurance accounting. Software tests are not financial validation or investment return evidence. Nothing here is personalized financial advice; no return is guaranteed.
