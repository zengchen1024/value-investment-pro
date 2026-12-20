---
name: value-investing-pro
description: Conduct code-first, evidence-led long-term value investment research for listed non-financial businesses, especially Shanghai and Shenzhen A shares. Use for persistent resumable research workflows, data collection and archive snapshots, financial statements and announcements, four-scenario valuation and independent audits, program-generated reports with manifests, structured AI assumptions handoff, independent adversarial review/re-review, opportunity cost and decision logs. Use deterministic code for extraction, validation, calculation, reporting and rule execution; reserve AI for business interpretation and explicitly documented forecasts. Never automatically trade or claim guaranteed returns. Abstain from decision certification when evidence, economics or user risk policy is unresolved.
---
# Value Investing Pro 4.0 research Skill (thin)

This Skill is a short operating guide over the shared local application services. The CLI and MCP tools call the same code; do not reimplement calculations or invent data in prose. Read the referenced contract files only when needed.

## Non-negotiable rules
- **Code first, evidence bound.** Use local MCP tools or `vip` CLI for collection, snapshots, metrics, forecasts, audits, reports and gates. Missing/conflicting/unsupported values remain **UNKNOWN**, never zero. Historical facts, derivations, assumptions and unknowns stay separate.
- **No forged authority.** The analysis agent cannot set `source_status`/`economic_status` PASS, human review, review judgments, user-confirmed risk policy or verified alternatives. Human review is a separate local CLI `register-review` step; without it gates remain UNKNOWN and decision is DEFER. AI adversarial reviews are explicitly unverified-independence artifacts, never human approval.
- **No trades, no guarantees.** Actions are review suggestions only. Stress/sensitivity/value ranges are conditional, not guarantees or statistical confidence intervals. Never claim live/synthetic tests prove investment returns.
- **Keep user data private.** Use an explicit local database (`--db`/`VIP_DB`/config/default); tests use temporary databases. Never commit databases, keys, positions or private research. Do not run `vip db migrate/restore` on a real user database without explicit authorization.
- **Think with value-investing lenses, not scores.** Use the existing framework (Graham, Buffett, Munger, Lynch, Fisher, Marks, Duan Yongping, Templeton) to ask research questions, link evidence IDs and deterministic gates, and state the strongest counterargument and falsification conditions. No mechanical score replaces judgment.

## One-command research
1. **Preflight:** run `vip doctor` (and `vip doctor --online` when network environments change); record failures and versions. Read [v3-data-pipeline.md](references/v3-data-pipeline.md) and [workflow-and-report.md](references/workflow-and-report.md).
2. **Start:** write a request JSON with `idempotency_key`, `symbol`, `cutoff`, `actual_period`, optional `collect` (`fetch:true` performs bounded live collection; default archived mode makes no network request), structured `assumptions` or `case`, optional `narrative`, and explicit `allow_unreviewed` only when you intentionally proceed without human review.
   ```bash
   vip research start request.json
   vip workflow status WORKFLOW_ID
   vip workflow verify WORKFLOW_ID
   ```
   Select the database with the global option `vip --db PATH ...` (or `VIP_DB` / config; precedence CLI > environment > local config > default).
   The persistent workflow runs: collect → normalize → snapshot → historical_metrics → NEEDS_AI → forecast → valuation → mathematical_audit → NEEDS_REVIEW → opportunity_risk → decision → report → archive. It pauses with a clear status at `NEEDS_AI` (no structured handoff yet) or `NEEDS_REVIEW` (no valid separate human review). Same idempotency key replays without duplicate artifacts; changed inputs invalidate downstream stages while old attempts/artifacts remain.
3. **Structured AI handoff (NEEDS_AI):** build assumptions per [model-contract.md](references/model-contract.md) and [v3-case-and-review.md](references/v3-case-and-review.md), including evidence-bound baseline provenance and `forecast_provenance` for every variable (path/range, evidence IDs, rationale, counterarguments, falsification conditions). Submit with `workflow submit-assumptions WORKFLOW_ID ASSUMPTIONS.json` or MCP `workflow_submit_assumptions`. Never put gate/human approval fields in the handoff.
4. **Human review pause (NEEDS_REVIEW):** if research needs a certified review, ask a human to inspect sources/case/economics and run the separate local CLI `vip --db DB register-review CASE.json REVIEW.json`, then `vip --db DB workflow resume WORKFLOW_ID`. If review is unavailable, keep UNKNOWN/DEFER and provide conditional business analysis. `allow_unreviewed:true` must be explicit and never becomes a PASS.
5. **Independent adversarial review and re-review:** use `get_adversarial_bindings`, `submit_adversarial_review` (findings with `finding_id`, severity, evidence, suggested fix), `submit_review_response` (primary researcher; not closure) and a re-review with `responses_to_previous`. Reviews bind case/bundle/result hashes; changes make them stale. Identity is not authenticated locally; do not claim certified independent/human review.
6. **Report and verify:** the report stage program-generates fields, units, tables, Markdown and manifest; AI narrative only uses `{{field:<field_id>}}` placeholders and is rejected if it copies key amounts. Verify with:
   ```bash
   vip workflow report WORKFLOW_ID
   vip workflow verify-report WORKFLOW_ID
   ```
   Present value range, sensitivity, downside/survival risk, falsification conditions, UNKNOWN gaps, action gate status and next review. Never label DEFER as HOLD/SELL or a trade.
7. **Compare and learn:** alternatives must be independently stored/computed runs (`compare_opportunities`/`--alternative-run-id`), same currency/cutoff/horizon; use [audit-and-decisions.md](references/audit-and-decisions.md) and [report-template.md](references/report-template.md) for the decision log. Review records remain append-only; do not overwrite prior decisions.

## References and quick checks
- [investment-framework.md](references/investment-framework.md) — lenses, moat, capital allocation, reverse DCF/multibagger and strongest bear argument.
- [model-contract.md](references/model-contract.md) — deterministic financial model, policies, survival risk, provenance and applicability.
- [v3-case-and-review.md](references/v3-case-and-review.md) — case/review schema, `build-case`, reviews and gates.
- [workflow-and-report.md](references/workflow-and-report.md) — workflow stages/statuses/artifacts/requests, AI handoff, adversarial review and report manifest verification.
- [v3-data-pipeline.md](references/v3-data-pipeline.md) — data sources, snapshots, metrics, PDF candidates and tools.
```bash
vip tools
vip demo
vip call workflow_start args.json
python -m unittest discover -s tests -v
```
The demo and examples are synthetic and must return DEFER; they are not real research or investment advice. Legacy wrappers under `scripts/` and `vip run` remain compatible.
