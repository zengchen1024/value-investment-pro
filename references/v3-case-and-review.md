# V3 case and review contract

Use `examples/v3_case.json` (synthetic) for the complete model fields. The four scenario model schema is the V2.1 unified forecast described in `model-contract.md`.

Required case fields:
- `symbol`: six digit SH/SZ ticker with suffix, e.g. `300750.SZ`.
- `as_of`: ISO date cutoff; `actual_period`: latest actual report period, ISO date, not automatically assumed to be year-end forecast base.
- `valuation_date_basis`: `year_end_actual` or `year_end_approximation`. Year-end actual requires cutoff equals actual period equals model valuation date; near-year-end approximation <=31 days. All scenarios share same base, bridge, price, valuation date, units, risk-neutral model parameters and minimum cash.
- `held`: true/false, user fact. `scenarios`: bear/base/bull/stress model objects. `scenario_rationales`: evidence-based assumption narratives. `baseline_provenance`: opening fields plus `bridge.FIELD` and `price`; each `kind` actual/estimate/judgment, `rationale`, `evidence_ids` referring to `prepare_evidence.source_ids`. Missing provenance blocks economic approval.
- `primary_claims`: list of source candidates selected after inspecting page semantics. Each includes `raw_id`, `filing_id`, `symbol`, `period`, `scope`, `metric`, `page` (1-based), `raw_unit`, `numeric_index` (0-based token after matched label), `expected_value` in canonical unit. Obtain candidates through `suggest_primary_claims`; never treat first match as certified. Missing rows don't become zero.

`prepare_evidence` derives actuals from latest dated archived facts, checks official PDF numeric matches where present, compares vendor/primary values, derives FCF = OCF-capex, checks balance and EPS. Required actual fields: revenue, cost, OCF, capex, assets, liabilities, total equity, shares, parent net income, weighted-average EPS denominator shares and basic EPS. Ending shares and weighted-average shares are distinct. Some fields require footnote extraction and can remain missing. Network close must be recent (<=7 days); model price must match archive. For year-end actual, revenue/shares/equity must match. Approximation requires explicitly justified forecast-to-opening bridge; no claim of exact-date value.

The V3 runner **ignores** AI-entered `actual`, `evidence`, `facts`, `primary_sources_reviewed`, `audit.reviewed`, `risk_policy`, `judgments` and `alternatives` as gate authority. Legacy files may be retained for regression but do not use them to approve new actions. The numeric scenario can still run as a diagnostic even when evidence is incomplete; DEFER must be prominent. A malformed financial model or invalid price/timing/ordering raises an error and the CLI returns DEFER.

## Separate local review (optional for research; required for certified gates)
The analysis agent may write findings and request a genuine human review, but **must not create, edit, approve or register the human attestation itself**. A human independently checks the case, archived source pages and economics. Use `prepare_evidence` to obtain bundle digest and `run_research` to obtain case digest. The human can copy and complete `examples/review_template.json` (default UNKNOWN), with exact digests, name, explicit source and economic findings, `source_status`, `economic_status` and qualitative judgments. A source PASS additionally requires every critical actual to have a numeric match from fetched official PDF, no missing/conflicting actuals, and a fetched recent price. An economic PASS additionally requires complete baseline provenance and no data errors or missing actuals. Arithmetic must pass separately regardless of review. PDF numeric match does not certify accounting semantics; the reviewer checks period, columns, unit, currency, scope and revisions. Local review is an attestation, not authenticated identity/signature. Protect the review/database from an untrusted agent; do not mistake this workflow for adversarial security.

Only a human who has reviewed the material should run:
```bash
python scripts/vip.py --db PATH register-review CASE.json REVIEW.json
python scripts/run.py CASE.json --db PATH
```
Review invalidates if case or archived source bundle changes. If human review unavailable, retain UNKNOWN, provide a conditional business analysis and DEFER. `risk_policy` must be in this separately registered review; use `user_confirmed:false` and nulls if unknown. For user's 30%-50% range, show endpoints, no arbitrary midpoint or maximum position unless confirmed. Do not invent consent.

`run_research(case,alternative_run_ids)` uses stored independent alternative research cases, recalculates each from raw assumptions/archives, compares same date/currency/10-year horizon. Minimum two distinct alternatives required, no self comparisons, no `verified:true` shortcuts. Uses simple base IRR and stress intrinsic-value loss dominance; not a full portfolio optimizer. Candidate reviews may be absent => UNKNOWN. A worse opportunity comparison is not an automatic sell trigger.

The output contains `case_sha256`, `bundle_sha256`, `data`, four scenarios, `independent_audit`, `gates`, `comparison`, sensitivity, review action and `run_id`. Retain case and full DB; no order execution. Review actions and model confidence are not guarantees.
