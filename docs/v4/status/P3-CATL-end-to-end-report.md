> 历史证据说明（2026-12-20 P3 补修）：本文件是 P3-02 阶段以 `vip-report-1` 和英文展示格式生成并保留的真实联网端到端报告原文；按负责人要求未重新执行企业深度研究/联网验证。内部规范值、门槛与冻结结果未改变；当前代码已使用中文显示与 `vip-report-data-2`/`vip-report-manifest-2`（工作流策略 `vip-report-2`），旧工作流恢复时会重新生成报告并通过严格重算校验。本历史文件仅作阶段证据保留。

# Research Report: 300750.SZ (cutoff 2026-12-18)

**Program-generated fields and AI qualitative narrative are separated. This is decision support, not investment advice or an order; no return is guaranteed.**

## 1. 结论与置信边界

- Decision action: DEFER — data or audit gate not passed
- Source status: UNKNOWN; Economic status: UNKNOWN; Review state: ABSENT
- Model applicability: APPLICABLE — Structured declaration: non-financial operating company, going concern.
- Market price: 205.3 CNY/share

## 2. 历史财务事实（程序生成）

UNKNOWN means absent/unverified data, never zero.

| Metric | Value (program field) | Unit | Status |
| --- | --- | --- | --- |
| revenue | 423.7018 CNY_bn | CNY_bn | AVAILABLE |
| cost | 312.3833 CNY_bn | CNY_bn | AVAILABLE |
| ocf | 133.22 CNY_bn | CNY_bn | AVAILABLE |
| capex | 42.3446 CNY_bn | CNY_bn | AVAILABLE |
| assets | 974.8275 CNY_bn | CNY_bn | AVAILABLE |
| liabilities | 603.8012 CNY_bn | CNY_bn | AVAILABLE |
| equity | 371.0263 CNY_bn | CNY_bn | AVAILABLE |
| shares | 4.5638 shares_bn | shares_bn | AVAILABLE |
| net_income_parent | 72.2013 CNY_bn | CNY_bn | AVAILABLE |
| eps_basis_shares | UNKNOWN | shares_bn | UNKNOWN |
| eps | 16.14 CNY/share | CNY/share | AVAILABLE |
| fcf | 90.8754 CNY_bn | CNY_bn | AVAILABLE |

## 3. 条件估值、价值区间与压力（程序生成）

- Value range basis: Conditional bear/base/bull/stress scenario range; not a statistical confidence interval.

| Scenario | Status | Intrinsic value/share | Exit value/share | Buy ceiling | Return ceiling | Investor IRR | Terminal share EV | Survival trigger |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bear | VALUED | 281.0835 CNY/share | 248.0439 CNY/share | 104.9535 CNY/share | 104.9535 CNY/share | 3.93% | 0.4576 | UNKNOWN |
| base | VALUED | 392.4273 CNY/share | 444.5413 CNY/share | 179.8081 CNY/share | 179.8081 CNY/share | 10.37% | 0.5177 | UNKNOWN |
| bull | VALUED | 469.9856 CNY/share | 588.3911 CNY/share | 233.6217 CNY/share | 233.6217 CNY/share | 13.61% | 0.5453 | UNKNOWN |
| stress | VALUED | 191.9485 CNY/share | 149.8854 CNY/share | 63.383 CNY/share | 63.383 CNY/share | -1.56% | 0.5191 | UNKNOWN |

| WACC shock | WACC | Exit multiple factor | Status | Value/share | Exit value/share | Buy ceiling | Downside vs base |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0.01 | 0.1 | 0.8 | OK | 177.3716 CNY/share | 119.9083 CNY/share | 53.7312 CNY/share | 0.548 |
| 0.01 | 0.1 | 0.7 | OK | 177.3716 CNY/share | 104.9198 CNY/share | 48.9053 CNY/share | 0.548 |
| 0.02 | 0.11 | 0.8 | OK | 166.0427 CNY/share | 119.9083 CNY/share | 53.7312 CNY/share | 0.5769 |
| 0.02 | 0.11 | 0.7 | OK | 166.0427 CNY/share | 104.9198 CNY/share | 48.9053 CNY/share | 0.5769 |

| WACC | Terminal growth | Intrinsic value/share | Terminal share EV | Status | Reason |
| --- | --- | --- | --- | --- | --- |
| 0.08 | 0.01 | 432.8717 CNY/share | 0.5509 | OK | UNKNOWN |
| 0.08 | 0.02 | 445.8828 CNY/share | 0.5666 | OK | UNKNOWN |
| 0.08 | 0.025 | 453.9928 CNY/share | 0.5759 | OK | UNKNOWN |
| 0.08 | 0.03 | 463.6005 CNY/share | 0.5864 | OK | UNKNOWN |
| 0.09 | 0.01 | 385.4603 CNY/share | 0.5069 | OK | UNKNOWN |
| 0.09 | 0.02 | 392.4273 CNY/share | 0.5177 | OK | UNKNOWN |
| 0.09 | 0.025 | 396.5837 CNY/share | 0.5239 | OK | UNKNOWN |
| 0.09 | 0.03 | 401.3383 CNY/share | 0.5309 | OK | UNKNOWN |
| 0.1 | 0.01 | 348.7059 CNY/share | 0.4666 | OK | UNKNOWN |
| 0.1 | 0.02 | 352.2802 CNY/share | 0.4735 | OK | UNKNOWN |
| 0.1 | 0.025 | 354.3211 CNY/share | 0.4773 | OK | UNKNOWN |
| 0.1 | 0.03 | 356.5796 CNY/share | 0.4815 | OK | UNKNOWN |
| 0.11 | 0.01 | 319.4055 CNY/share | 0.4297 | OK | UNKNOWN |
| 0.11 | 0.02 | 321.0151 CNY/share | 0.4335 | OK | UNKNOWN |
| 0.11 | 0.025 | 321.8785 CNY/share | 0.4355 | OK | UNKNOWN |
| 0.11 | 0.03 | 322.7906 CNY/share | 0.4375 | OK | UNKNOWN |
| 0.12 | 0.01 | 295.521 CNY/share | 0.396 | OK | UNKNOWN |
| 0.12 | 0.02 | 295.9753 CNY/share | 0.3972 | OK | UNKNOWN |
| 0.12 | 0.025 | 296.17 CNY/share | 0.3977 | OK | UNKNOWN |
| 0.12 | 0.03 | 296.3382 CNY/share | 0.3982 | OK | UNKNOWN |

## 4. 主要下行风险

- Stress status: VALUED; stress value/share: 191.9485 CNY/share; stress loss vs price: 0.065
- Survival scenarios: UNKNOWN
- Stress and sensitivity outputs are conditional tests, not maximum-loss guarantees or statistical confidence intervals.

## 5. 决策门槛与行动审查状态（程序生成）

| Gate | Status |
| --- | --- |
| audit | UNKNOWN |
| evidence | UNKNOWN |
| fatal_risk_absent | UNKNOWN |
| margin | FAIL |
| model_applicability | PASS |
| opportunity | UNKNOWN |
| quality | UNKNOWN |
| return | FAIL |
| solvency | PASS |

- Automatic trading: false; review action only. DEFER is not a trade or hold recommendation.
- No valid separate human review: review_state=ABSENT; human review is not forged.

## 6. 研究问题、证据与价值投资框架（不机械评分）

Lenses generate research questions and link existing evidence and deterministic gates; they do not produce a numeric investment score or guarantee returns.

- **能力圈与可理解性（Duan Yongping / Buffett）**: 商业模式、会计口径和估值模型是否在能力圈内且已通过适用性门禁？ Gate `model_applicability`=PASS; evidence refs=meta.applicability_basis; status=UNKNOWN
- **护城河与长期经济性（Buffett / Fisher）**: 收入、利润率、自由现金流与投入资本回报是否有可追溯证据支持可持续竞争优势？ Gate `evidence`=UNKNOWN; evidence refs=historical.revenue, historical.net_income_parent, historical.ocf, historical.capex; status=UNKNOWN
- **资本配置与管理层（Buffett / Munger）**: 再投资、分红、回购、债务与少数股东安排是否审慎且与股东长期利益一致？ Gate `audit`=UNKNOWN; evidence refs=historical.equity, historical.shares; status=UNKNOWN
- **财务安全与生存风险（Graham / Munger）**: 压力情景下现金储备、融资约束和退出价值是否足以避免永久性资本损失？ Gate `solvency`=PASS; evidence refs=risk.stress.status, risk.stress.per_share; status=UNKNOWN
- **估值与安全边际（Graham / Marks）**: 价格相对条件价值区间、回报门槛与安全边际是否提供足够补偿？ Gate `margin`=FAIL; extra gates=return:FAIL; evidence refs=market.price, valuation.base_buy_ceiling, valuation.value_range_basis; status=UNKNOWN
- **反方、证伪与机会成本（Munger / Lynch）**: 最强反方论据、可观察证伪条件和替代机会比较是否被显式记录？ Gate `opportunity`=UNKNOWN; evidence refs=decision.reason; status=UNKNOWN
- **能力圈/可理解性**: Is the business within the circle of competence and is the industrial FCFF model applicable? Evidence IDs=6f90f50a21aaec3b1026e639cde873221444f85a70f4c9e126f2d56052f53d27; status=UNKNOWN; no numeric score.
- **护城河/资本配置**: Do archived facts and assumptions support a durable moat and capital allocation quality? Evidence IDs=6f90f50a21aaec3b1026e639cde873221444f85a70f4c9e126f2d56052f53d27; status=UNKNOWN; no numeric score.
- **反方/证伪**: What strongest counterargument and observable falsification would invalidate the base path? Evidence IDs=6f90f50a21aaec3b1026e639cde873221444f85a70f4c9e126f2d56052f53d27; status=UNKNOWN; no numeric score.

## 7. 最关键三项证据（按字段/来源引用，无收益排序）

1. Field `historical.revenue` — frozen evidence ID `6f90f50a21aaec3b1026e639cde873221444f85a70f4c9e126f2d56052f53d27` (raw_id `38528916cc7334d10c9dcb7ca1eac7a947707c8dcf4bd96ad33cf2116c1abc9b`, unit CNY_bn).
2. Field `historical.ocf` — frozen evidence ID `d3071d38b309f9ac591762321c015f89daf1c4348e18dc16e7976d67e82c5045` (raw_id `4e7138e1944af221f110d1b2723fa1353befd50ff0d95d3665d3f0c6fbc28ec8`, unit CNY_bn).
3. Field `historical.net_income_parent` — frozen evidence ID `27bc32920e7ea3f5b5b3863638f3de58493b8562ff244b8cc8f58deb65d10269` (raw_id `38528916cc7334d10c9dcb7ca1eac7a947707c8dcf4bd96ad33cf2116c1abc9b`, unit CNY_bn).

## 8. 证伪条件与未知

- 300750.SZ: FY2026e revenue below 449.505 CNY_bn or EBIT margin below 18.0% would falsify the illustrative base operating bridge.
- 300750.SZ: classification as a financial institution, restructuring or complex-financial business would falsify model applicability.

## 9. AI 定性分析（自然语言，不替代程序数字；自由数字保留抽查）

### business_quality

This illustrative exercise uses archived FY2025 snapshot facts and an explicit one-year 2026e bridge; historical revenue field is 423.7018 CNY_bn. It is not a full qualitative industry study and no investment merit is asserted.

### capital_allocation

Modeled distributions and financing are illustrative assumptions; see market price 205.3 CNY/share and stress value per share 191.9485 CNY/share for conditional context only.

### counterarguments

The base path uses flat illustrative growth, normalized margins and an explicit bridge; missing inputs such as UNKNOWN remain UNKNOWN and require independent evidence. A human reviewer must challenge assumptions before any certified reliance.

### executive_summary

Illustrative end-to-end workflow exercise only; not investment advice or a recommendation. The 2026e opening base is an explicit illustrative bridge, not reported FY2026 actual; eps_basis_shares remains UNKNOWN, never zero. Conditional base intrinsic value reference is 392.4273 CNY/share; decision gate is DEFER; source/economic gates remain UNKNOWN/UNKNOWN because no separate human review is registered. Adversarial AI review identity is not authenticated.

### monitoring

No ongoing monitoring schedule is certified by this illustrative run; the workflow pauses without human review and decision remains DEFER.

### unknowns

- eps_basis_shares and any other missing actuals remain UNKNOWN, never zero.
- No separate human review or semantic filing review was performed for this illustrative workflow run.
- The 2026 year-end base is an illustrative bridge, not reported FY2026 actual data.
- Local platform cannot authenticate adversarial reviewer identity; adversarial AI review is not certified human review.

Cited program field IDs: historical.revenue, market.price, risk.stress.per_share, historical.eps_basis_shares, valuation.base.per_share, decision.action, meta.source_status, meta.economic_status

Freeform-number verification: NOT_AUTOMATICALLY_VERIFIED (spot-check retained).

## 10. 独立反方审查状态

- Rounds: 2; latest status: CURRENT_UNVERIFIED_INDEPENDENCE; stale: False; identity_authenticated: False
- Latest reviewer (declared, identity not authenticated): independent-adversarial-ai-live-round2; role: independent_adversarial_ai
- Adversarial AI review is not human review and cannot set source/economic gates to PASS; stale reviews require re-review after input/result changes.

## 11. 警告与限制

- Not a trade; scenario values are conditional.
- Source numerical matches do not prove semantic validity; independent local review required.
- Year-end convention only; vendor snapshots are not certified point-in-time history.
- Stress scenario is a conditional test, not a maximum possible loss guarantee.
- Natural-language free numbers outside field placeholders are not automatically verified; spot-check retained.

Program formula version: vip-model-2-p2-1; source result hash: `07e079d39dbf9f83e4da92fa71ff831ed4dc504ad0c1ea104a1d47cc68be9cd8`.
