# Persistent research workflow, AI handoff, adversarial review and report verification

The CLI and MCP tools call the same application services (`src/vip/v3/workflow.py`,
`adversarial.py`, `report.py`) over SQLite schema v3. Research runs are persistent,
resumable, hash-verifiable and content-addressed; no background daemon is required.

## Concurrency exclusion
Workflow mutations (`start`, `resume`, `submit_assumptions`, `update_request` and adversarial review submit/response) acquire a simple non-blocking per-database exclusive sidecar lock (`<db>.workflow.lock`, POSIX `flock`/Windows `msvcrt` plus an in-process guard). Concurrent calls for the same database are rejected immediately with a clear `WorkflowBusyError` (`in progress`) instead of racing; the lock is released on success, validation error or exception, and the sidecar file is intentionally left on disk. Read-only status/verify/report endpoints do not acquire the write lock. Retry after the active operation completes; never delete the lock file to bypass it.

## Research modes (explicit `research_mode` in request)
- `ordinary_research` (`ordinary`): single-pass conditional research; skips `NEEDS_REVIEW` automatically with explicit disclosure (source/economic gates stay UNKNOWN without a real human review), requires no adversarial review, and cannot certify positive action (`positive_action_certification=UNKNOWN`; never `BUY_REVIEW`).
- `deep_research` (`deep`): skips human review like ordinary but requires a current independent adversarial AI review with no unresolved `CRITICAL`/`MAJOR` findings. Missing/stale/unresolved-major review sets workflow `NEEDS_ADVERSARIAL_REVIEW`; submitting or re-reviewing the adversarial review auto-resumes and updates decision/report, still without positive action certification.
- `formal_action_review` (`formal`): rejects `allow_unreviewed:true`; requires separate local human `register-review` plus a current valid adversarial review (`NEEDS_ADVERSARIAL_REVIEW` until then) plus all deterministic gates. Only formal mode can produce `BUY_REVIEW` and `positive_action_certified=true` through `positive_action_certification=PASS` (formal mode + adversarial gate PASS with no unresolved CRITICAL/MAJOR + all other gates PASS).
- Omitting `research_mode` preserves legacy behavior for backward compatibility. Status exposes `research_mode`, `awaiting` (`structured_ai_handoff`/`human_review`/`adversarial_review`), `adversarial_review_gate`, `positive_action_certification`, `positive_action_certified`, and masks stale decision summaries with a warning.

## Stages and statuses
Stages are fixed and ordered:
`collect → normalize → snapshot → historical_metrics → NEEDS_AI → forecast → valuation → mathematical_audit → NEEDS_REVIEW → opportunity_risk → decision → report → archive`.
Stage statuses are `PENDING/RUNNING/PASSED/FAILED/NEEDS_AI/NEEDS_REVIEW/SKIPPED`; workflow statuses additionally include `PAUSED`, `NEEDS_ADVERSARIAL_REVIEW`, `STALE`, `CORRUPT`, `COMPLETED`. `SKIPPED` is only allowed for NEEDS_REVIEW with a logged reason (explicit `allow_unreviewed` legacy or ordinary/deep mode) and never substitutes for a human approval or required gate.

Each stage attempt is stored append-only (`workflow_stages`) with `PENDING/RUNNING/PASSED/FAILED/NEEDS_AI/NEEDS_REVIEW/SKIPPED`, attempt number, input digest, input/output artifact IDs, JSON log and error. `SKIPPED` requires a non-empty reason and is only used for an explicitly allowed skipped human-review step; it never substitutes for a required gate. Failures/interruption leave records in place; `resume` retries the failed/unfinished stage, reuses valid upstream stages, and invalidates downstream stages when inputs/upstream artifacts change. Old attempts and artifacts are never deleted. Two workflows with the same `idempotency_key` reuse the same run; an identical request returns `idempotent_replay=true` with no new attempts/artifacts; changed inputs update the run and recompute stale downstream stages.

Artifacts are content-addressed: `artifact_id = sha256(canonical({media_type, sha256(body)}))`; `workflow verify` checks every body digest, content ID, workflow body digest and stage reference. The snapshot stage persists a frozen formal snapshot (`snapshots` + `snapshot_facts`) and later stages bind to that exact snapshot, so later archive changes do not alter an existing workflow.

## One-command request (CLI and MCP)
Request JSON:
```json
{
  "idempotency_key": "unique-key",
  "symbol": "300750.SZ",
  "cutoff": "2026-12-18",
  "actual_period": "2025-12-31",
  "collect": {"fetch": false, "start": "2024-01-01", "filing_pages": 1},
  "held": false,
  "research_mode": "ordinary_research|deep_research|formal_action_review",
  "allow_unreviewed": false,
  "alternative_run_ids": [],
  "assumptions": {"...": "structured compact build spec OR wrapper {'schema':'vip-ai-assumptions-1','assumptions': spec, ...}"},
  "case": {"...": "alternative full validated case"},
  "narrative": {"executive_summary": "Qualitative text using {{field:valuation.base.per_share}} only for key values."}
}
```
Exactly one of `case` / `assumptions` may be present (or neither to pause at `NEEDS_AI`). `collect.fetch=true` performs bounded provider collection inside the collect stage; default archived mode makes no network request. `research_mode` selects ordinary/deep/formal semantics above (formal rejects `allow_unreviewed:true`). `allow_unreviewed=true` is only a legacy explicit skip; it records a reason while source/economic gates remain UNKNOWN and decision remains DEFER. Never use it to claim review approval.

CLI:
```bash
vip --db DB research start REQUEST.json        # single-command research aliases workflow start
vip --db DB workflow start REQUEST.json [--stop-after STAGE]
vip --db DB workflow status WORKFLOW_ID [--no-verify]
vip --db DB workflow resume WORKFLOW_ID [--request REQUEST.json] [--stop-after STAGE]
vip --db DB workflow list
vip --db DB workflow verify WORKFLOW_ID
vip --db DB workflow submit-assumptions WORKFLOW_ID ASSUMPTIONS.json
vip --db DB workflow report WORKFLOW_ID
vip --db DB workflow verify-report WORKFLOW_ID
vip --db DB workflow artifact ARTIFACT_ID [--out PATH]
vip --db DB call workflow_start ARGS.json
```
MCP tools (shared service): `workflow_start`, `workflow_status`, `workflow_resume`, `workflow_list`, `workflow_submit_assumptions`, `workflow_verify`, `workflow_get_artifact`, `get_adversarial_bindings`, `submit_adversarial_review`, `submit_review_response`, `list_adversarial_reviews`, `get_workflow_report`, `verify_workflow_report`.

## AI handoff contract
The canonical AI handoff is structured assumptions (`build_case` compact spec with `model`, `scenarios`, `scenario_rationales`, `baseline_provenance`, `forecast_provenance`, `falsification_conditions`, structured `company_type`/`operating_status`); NEEDS_AI strictly validates complete falsification/baseline/forecast provenance and research-question evidence IDs and fails otherwise. A pre-built full `case` is accepted only as a legacy/non-canonical handoff (`canonical_structured_handoff=false` with warning in the handoff artifact/log) and is not strictly provenance-validated; prefer structured assumptions. Optional wrapper metadata may include `research_questions`, `unknowns`, `qualitative`, `business_analysis`, `industry_analysis`, `capital_allocation`, `counterarguments`, `monitoring`, `key_evidence`, `narrative`. Every forecast variable requires variable(s), path/range, evidence IDs, rationale, counterarguments and falsification conditions. Historical facts (actual), derivations, assumptions and UNKNOWN remain separate.

The AI handoff cannot set `source_status`, `economic_status`, `human_review`, review judgments/approvals, verified alternatives or user-confirmed risk policy; such attempts fail the NEEDS_AI stage. Legacy false/UNKNOWN gate placeholders in example cases are stripped with a warning, and `primary_sources_reviewed=true` / `audit.reviewed=true` are rejected. `research_questions` must not include numeric score fields; the report maps investment lenses to questions, evidence references and deterministic gates without a mechanical score.

## Human confirmation pause/resume
Without a valid separately registered human review, `NEEDS_REVIEW` pauses the workflow (`status=NEEDS_REVIEW`). A human reviews the case/sources/economics and runs the separate local CLI:
```bash
vip --db DB register-review CASE.json REVIEW.json
vip --db DB workflow resume WORKFLOW_ID
```
AI/MCP tools cannot register or approve this review. Local registration is an attestation, not authenticated identity.

## Independent adversarial AI review and re-review
1. `get_adversarial_bindings(workflow_id)` returns current `case_sha256`, `bundle_sha256`, `result_sha256`.
2. An independent adversarial reviewer submits `submit_adversarial_review` with `reviewer`, optional binding hashes (must match current `case_sha256`/`bundle_sha256`/`result_sha256`/`evaluation_sha256`/`decision_sha256`), `findings` (`finding_id`, `severity` CRITICAL/MAJOR/MINOR/INFO, `claim`, `evidence`, optional `evidence_ids`, `suggested_fix`) and optional `summary`. It cannot approve gates, cannot use a human role, and cannot set human review/status fields.
3. Primary researcher records `submit_review_response` with `changes_summary` and per-finding responses. This is not independent closure; findings stay open.
4. After revising inputs, the next independent review supplies `supersedes` (or defaults to the latest) and `responses_to_previous` covering every prior `finding_id` with status RESOLVED/ADDRESSED/PARTIAL/NOT_ADDRESSED/STILL_OPEN plus rationale. All prior findings must be addressed; new findings remain open until a later re-review.
5. Any case/bundle/result/evaluation/decision change (including substantive human review content or alternatives) makes bound reviews stale automatically (`stale=true`); stale reviews cannot be claimed current and must be re-reviewed with `submit_adversarial_review`. Review self-submission does not stale itself; the evaluation binding hash excludes adversarial gate fields only. The platform cannot prove reviewer independence; every record sets `identity_authenticated=false` with a limitation note and never claims certified independent or human review.
6. Positive-action gate: `adversarial_review` is PASS only for a current review with no unresolved CRITICAL/MAJOR findings (open minor/info disclosed); missing review is UNKNOWN, stale/invalid review or unresolved major/critical is FAIL, identity_authenticated=false is always disclosed in gate basis, warnings, status and report. `positive_action_certification` is PASS only in explicit formal_action_review mode with all gates and adversarial gate PASS. Workflow decision/report re-finalize on review submission; deep/formal workflows auto-resume on adversarial review submission when waiting at NEEDS_ADVERSARIAL_REVIEW.

## Program report, manifest and tamper detection
The report stage generates three artifacts: structured `report_data` (program fields + tables), `report_markdown`, and `report_manifest`. Program fields cover historical actuals (UNKNOWN for missing, never zero), scenario valuation/exit/IRR, value range, stress/combined stress, sensitivities, deterministic gates, decision and metadata, each with field ID, raw canonical value, raw canonical `unit`, `display_unit`, format, Chinese `display`, status and source path. Tables reference field IDs and carry Chinese labels/explicit display units. Markdown headings, labels, tables, statuses and precision notes are Chinese; display amounts use 亿元, shares use 亿股, per-share values use 元/股, ratios/percentages use `%`, with two display decimals. Display rounding only affects presentation: internal `value`/`unit`, frozen results, model calculations and manifest recomputation/verification standards remain unchanged.

AI qualitative narrative is separate and may reference program values only via `{{field:<field_id>}}` placeholders; unknown placeholders are rejected, copied key financial amounts (including rounded Chinese display numbers) in free text are rejected, and `economic_status`/`human_review`/`score`-like keys are rejected. Freeform numbers outside placeholders are not auto-verified; the manifest marks `freeform_numbers_verified=false` and spot-checking is retained.

Current report schemas are `vip-report-data-2` / `vip-report-manifest-2` and the report workflow strategy is `vip-report-2`; older report artifacts are invalidated/regenerated on resume rather than silently passing the new strict checks.

`report_manifest` binds `source_result_sha256`, field IDs/values/units/display_units/formats/displays/source paths, table hash, report data/markdown hashes, artifact IDs and AI narrative/review metadata. `verify_workflow_report` recomputes fields/tables from the frozen evaluation result, re-renders Markdown and compares all hashes; any changed number, unit, display_unit, display, field ID, table, narrative interpolation or artifact hash is detected and reported as `ok=false`. Program output never claims that free natural-language digits are fully verified.
