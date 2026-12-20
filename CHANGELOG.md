# P3-02 program-generated report verification, structured AI handoff, adversarial review and thin Skill

- `report.py` program report: 233 fields with field IDs, units, formats/status/source paths, program-rendered Markdown tables and manifest binding source result hash/artifact IDs; verification recomputes all program fields/tables/tables_by_id/framework/falsification/key evidence/contracts and compares workflow narrative/human review/adversarial summary/handoff question inputs, detecting tampered numbers, units, field IDs, tables, manifest metadata or rehashed data/Markdown.
- AI narrative references program values only via `{{field:<id>}}`; copied key financial amounts (including combined-stress/sensitivity) and forbidden gate/score keys rejected; freeform numbers marked not auto-verified.
- `adversarial.py`: independent adversarial AI review artifacts bound to case/bundle/result/evaluation/decision hashes, findings/severity/evidence/suggested_fix, primary response without closure, re-review supersedes + per-finding resolution, automatic stale invalidation on result/evaluation changes or downstream failure, unauthenticated-identity limitation disclosure, no human/gate approval; separate local CLI `register-review` remains sole human attestation path.
- Value-investing lenses mapped to research questions/evidence/deterministic gates without mechanical scoring; handoff research-question evidence IDs validated against frozen snapshot; canonical structured assumptions enforce complete provenance/falsification (full-case handoff explicitly legacy/non-canonical). CLI/MCP shared 42-tool registry and thin Skill with one-command `vip research start`; live three-company workflow/validation evidence with report verification and two adversarial review rounds.

# P3-01 persistent workflow state machine, schema v3 and resumable artifacts

- Schema v3 via existing migration mechanism: `workflows` (unique idempotency key, request digest, digest-protected body), append-only `workflow_stages` attempts with per-row digest (input digest, input/output artifact IDs, log, error, attempts), and content-addressed `artifacts`; legacy v0/v1/v2 readable/writable and upgraded only by explicit `vip db migrate` (chains `0->1->2->3`, `1->2->3`, `2->3`).
- `src/vip/v3/workflow.py`: 13-stage persistent research state machine (`collect→normalize→snapshot→historical_metrics→NEEDS_AI→forecast→valuation→mathematical_audit→NEEDS_REVIEW→opportunity_risk→decision→report→archive`), frozen persisted snapshots bound through forecast/valuation/audit/review, content-addressed artifacts, explicit full dependency invalidation, idempotent replay, pause/resume for NEEDS_AI and NEEDS_REVIEW, crash pointer reconciliation, integrity verification (`integrity_ok`/`CORRUPT`), runtime/version/model-id recording, strict structured assumptions validation and forbidden AI gate/human-review fields.
- `pipeline.register_review(..., snapshot_id=...)` / CLI `register-review --snapshot-id` / `prepare_evidence` snapshot pinning; `vip workflow ...` and `vip research ...` CLI with shared MCP workflow tools (`workflow_start/status/resume/list/submit_assumptions/verify/get_artifact`). Independent review 12 findings fixed; 377 tests pass.

# P2 corrections (vip-model-2-p2-1)

- Structured model applicability now requires recognized `company_type` (`non_financial_operating` / Chinese equivalents) and `operating_status` (`going_concern` / equivalents); arbitrary strings, negations, placeholders, missing fields and industry-only declarations return UNKNOWN; embedded financial/distress descriptions and contradictory industries return NOT_APPLICABLE.
- Reasonable negative EBIT margins allowed (bounded [-2.0, 1.0]); financing constraints, liquidity shortfalls, negative terminal FCFF, loss-making PE exit and negative operating exit values now return structured `SURVIVAL_RISK` results with null valuation fields and warnings instead of fabricated values or generic errors; both independent Decimal reconstruction and arithmetic audit verify survival branches; pipeline solvency gate fails and decision defers. `analytics.combined_stress` (alias `stress_sensitivity`) combines operating stress with WACC shocks and exit-multiple contraction using `sensitivity()` and validates shocked WACC bounds.
- EPS uses weighted-average shares while dividend per share uses `dividend_shares` under explicit `dividend_timing` (`year_end` default, `year_start` uses prior shares); rows expose both; legacy mode unchanged.
- Baseline, derived and forecast provenance strengthened: `fact_index` value/ID binding for actual facts and price; derived `inputs` must be subset of `evidence_ids`; per-scenario `forecast_provenance` covers all 21 canonical forecast variables with aliases, requires path/range/evidence/rationale/counterarguments/falsification conditions and blocks economic PASS when incomplete. Builder validates types/coverage/source binding/archived values and handles survival scenarios without crashing. Formula version synchronized across engine and both audits (`vip-model-2-p2-1`); examples and live three-company validation refreshed.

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

# 4.0.0.dev0 — P1 data quality and real-data acceptance

- Price acquisition keeps Eastmoney primary with bounded retry and adds a disclosed free Tencent unadjusted kline fallback; detailed balance mapping now provides share count and minority equity; `doctor` and `collect_company` surface fallback as degraded/partial.
- Incremental archive reuse covers financials, prices, filings, profile/universe and PDF downloads, with `refresh`, cache flags, updated observation time (A→B→A), `%PDF-` validation, and `ArchiveIntegrityError` propagation so tampering is not masked by fallback.
- Snapshots dedupe logically identical observations across raw snapshots, use deterministic sorted conflict/provider handling, include revision history in `snapshot_id`, and record `superseded` versions; later-published revisions preserve old cutoffs and same-publication/backdated corrections surface as explicit conflicts.
- Metrics add all-fact period coverage, canonical unit/scope checks, `evidence_meta`, strict balance/EPS tolerances, shares/minority-equity missing tracking, four numeric anomaly codes plus scope/unit anomalies, and formula/mapping version fields. Primary suggestions/verification bind expected values to archived vendor facts, include numeric index/provenance, add minority-equity scanning, and keep EPS auto-matching/UNKNOWN until column semantics are reviewed.
- Added offline regressions (`test_p1_providers.py`, `test_p1_data.py`, `test_p1_metrics.py`, doctor fallback test) and live three-company acceptance/endpoint evidence under `docs/v4/status/P1-*`. No financial model/valuation/decision rules or real user databases were modified; P2 not started.

# 4.0.0.dev0 — P1 corrections (review hardening)

- Data tools expose explicit `refresh`/`offline` modes in CLI and MCP (plus `vip call --refresh|--offline`) for Eastmoney/CNINFO/Tushare; legacy report-name archives and shared stock-list cache remain reusable, malformed cached JSON is rejected/refetched, and Tushare supports cached/offline/refresh paths with token safety unchanged.
- Schema v2 via existing migration mechanism: `raw_observations` separates first/last retrieval time (`first_retrieved_quality` flags migrated v0/v1 inference), `snapshots`/`snapshot_facts` persist formal research snapshots with verified content IDs, and `run_snapshots` pins runs/comparisons/alternatives. Legacy v0/v1 databases still run research without auto-migration; explicit `vip db migrate` upgrades `0->1->2` or `1->2` with pre-commit verification and rollback.
- Accounting-scope checks are semantic (not raw string equality) for gross/net margins, balance identity and base-year facts, including Chinese statement labels and mixed flow-basis rejection.
- Expanded detailed Eastmoney mappings (`eastmoney-map-3`, `vip-metrics-2`) for P2 financial fields with `missing_p2` reporting unavailable fields (`restricted_cash`, D&A) as UNKNOWN; fixed cash-equivalent ending balance mapping and renamed ambiguous dividend/equity-method fields.
- Review regression suite: 237 tests offline (system skip optional PDF; venv pypdf all pass). No financial model/valuation rules or real user databases changed in this correction; P2 model work starts next.



# 4.0.0.dev0 — P2-03 exit valuation, buyback, terminal and stress model

- Added optional versioned policies while preserving legacy defaults: `valuation_policy` (`parent_eps_pe` no bridge vs `operating_ev_bridge` terminal EV + terminal non-operating bridge once, fixed notes and key sets), `buyback_policy` (cash/reserve-capped repurchase, fixed or prior-EPS-PE price path, weighted-average/ending shares, cumulative cancelled/treasury shares, zero buyback allowed when prior EPS ≤ 0), `financing_policy` (allow_new_debt/max annual increase enforcement).
- Unified cash floor to `max(minimum_cash, operating_cash + restricted_cash)` with `minimum_cash` finite/non-negative validation; buyback capacity uses cash above this floor and excess cash stays non-negative.
- Terminal diagnostics/convergence: optional boolean `convergence_check` enforces `g <= explicit last revenue growth` plus reinvestment-rate guardrail (`g/ROIC <= 0.5` and `<= max(explicit last reinvestment, 0) + 0.25`); warnings for >60% terminal share and non-converged growth; sensitivity includes dynamic-cash terminal reserve growth and per-cell terminal share.
- Pipeline/share builder: scenarios share base/bridge/price/units/required_return/margin/minimum_cash/terminal/wacc/exit_pe and cash/nwc/valuation/buyback policies; scenario financing policies must be at least as restrictive by effective debt cap and need `financing_policy.<scenario>` provenance; stress scenario must be no more optimistic than base across operating, tax, interest, capex, DA, non-operating, payout, buyback, debt and NWC drivers; `stress_diagnostics` expanded and non-maximum-loss warning; `build_case` supports new policies, scenario financing overrides, optional exit_pe for operating mode, zero legacy buyback price under policy and convergence flag.
- Independent Decimal reconstruction and second-path `audit_model` now mirror all new formulas, policy disclosures, diagnostics, exit bridge/notes, exact result/row/valuation key sets and a common `1e-8 × max(1,|a|,|b|)` result tolerance; pipeline emits both `independent_audit` and `arithmetic_audit`. Provenance requires wacc, terminal growth/ROIC, explicit convergence_check, parent exit_pe, supplied policies and scenario financing policies. Legacy V2.1 entry rejects P2-03 policy fields.
- Added `tests/test_p2_03_finance.py`, `tests/test_p2_03_review.py`, enabled F-03/F-04/F-06/F-07/F-08 regression expectations, and updated V2.1 fixtures/documentation. Full offline suite: 313 tests OK (1 optional PDF skip). No real user database touched; no paid service introduced.


# 4.0.0.dev0 — P2-04 unified independent audit and economic review contract

- Added deterministic `pipeline.model_applicability`: APPLICABLE for declared going-concern non-financial companies, NOT_APPLICABLE for banks/insurance/securities/trust/financials/asset managers/funds/restructuring/liquidation/insolvency/complex financial instruments (Chinese/English, plurals, negated scopes and benign compounds handled), UNKNOWN for missing/placeholder declarations. NOT_APPLICABLE blocks `compute`/`evaluate`/`build_case`; UNKNOWN is explicit in output/gates/warnings; `engine.decide` treats an UNKNOWN/FAIL applicability gate as DEFER.
- Added `case.falsification_conditions` validation/output and `build_case` support for `company_type`, `industry`, `falsification_conditions`; `evaluate` emits `model_applicability`, `source_status`, `economic_status`, `review_state`, `value_range`, `downside`, and `economic_review_contract` (with `certification_note`, never conflating code output with the three-state economic status). `build_case` runs both independent audits; `run_financial_model` returns decimal reconstruction and second-path arithmetic audit.
- Hardened review contract: whitelisted review keys, exact judgment keys and type/evidence checks; economic PASS requires APPLICABLE declaration, non-empty falsification conditions, complete provenance and no missing/error actuals. Review body now binds `_review_context` including case/bundle hashes, engine/policy versions, independent/audit formula versions and data mapping/selection/metrics/p2-field versions; stale/legacy reviews are explicit (`LEGACY_UNBOUND`/`STALE_BUNDLE`/`STALE_CONTEXT`) and require re-registration.
- Re-ran three-company live validation (temporary schema-2 DB, cutoff 2026-12-18, price 2026-12-18 fetched with disclosed Tencent fallback, 2026 year-end explicit illustrative bridge, both exit modes, both audits, stress contract and full pipeline evaluation): all model/audit/stress checks pass; source/economic gates remain UNKNOWN/DEFER because archived `eps_basis_shares` is missing; evidence sanitized at `docs/v4/status/P2-04-three-companies-validation.json`.
- Added `tests/test_p2_04.py` (12 tests) and updated examples for the new contract; full offline suite 325 tests OK (1 optional PDF skip). No user database touched; no paid services; no push.


# 4.0.0.dev0 — P2 stage delivery

- Unified P2 stage report (`docs/v4/status/P2-STAGE-REPORT.md`) documents F-01–F-08 model changes, old/new valuation differences, P2-02/P2-03/P2-04 independent-review fixes, three-company illustrative live validation with explicit UNKNOWN data gaps, limitations and safety confirmations. Final actual test logs: system Python 3.14.4 without pypdf — 325 tests OK, 1 optional PDF skip (`P2-test-log-system-no-pypdf.txt`); isolated venv with pypdf 7.4.2 — 325 tests OK, 0 skipped (`P2-test-log-venv-pypdf.txt`). P2 stops before P3; no user database touched, no push.
