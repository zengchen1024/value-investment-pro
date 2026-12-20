# P2 统一阶段报告：财务模型修复、F-01～F-08、独立重建审计与三家企业验证

日期：2026-12-20
分支：`dev`
阶段范围：P2-01～P2-04（依据 `docs/v4/04-FINANCE.md`、`06-BACKLOG.md`、`07-ACCEPTANCE.md`）；前置 P1 补修已完成并提交 `d2cba6a`
本阶段提交：
- P2-01 `b3f2b9c` 历史 V2.0/V2.1 回归 fixtures 与已知缺陷预期
- P2-02 `98064e0` F-01/F-02/F-05 非经营收益现金化、动态现金、NWC 映射
- P2-03 `a793e60` F-03/F-04/F-06/F-07/F-08 退出估值、回购、终值、压力、桥接/时点
- P2-04 `5d477b3` 统一模型独立重建、模型适用性、经济审查契约、三家企业验证
- 本报告、最终测试日志与文档更新：见 `git log -1`（阶段收尾提交）

阶段结论：**PASS（P2 范围）**。三家企业验证仅用于模型适用性/算术/独立审计/压力契约演练，使用明确标识的 illustrative 假设，不构成投资建议、完整研究或收益证据。未进入 P3。

## 1. 阶段目标与实际完成范围

| 任务 | 目标 | 实际完成 | 证据 |
|---|---|---|---|
| P2-01 | V2.0/V2.1 历史回归 fixtures 与 F-01～F-08 已知缺陷预期 | 固化 CATL V2.0 DCF、V2.1 synthetic case/legacy 输出、P2 前 engine baseline；建立旧数学回归 + 已知缺陷测试（后续任务移除 expectedFailure 启用） | `tests/fixtures/v2_regression/`、`tests/test_p2_01_regression.py`、`docs/v4/status/P2-01.md` |
| P2-02 | F-01/F-02/F-05 与独立审计匹配 | 完成非经营收益拆分/现金化、动态经营/受限现金与终值储备、NWC 版本化分类/组件/警示/敏感性；重写独立重建与第二路径审计 | `tests/test_p2_02_finance.py`、`tests/test_p2_02_review.py`、`docs/v4/status/P2-02.md` |
| P2-03 | F-03/F-04/F-06/F-07/F-08 与旧入口兼容 | 完成互斥退出模式、动态回购/价格路径/加权与库存股、终值诊断/收敛护栏、融资约束/压力情景不变量/诊断、时点与桥接归属；builder 支持政策/情景融资/provenance | `tests/test_p2_03_finance.py`、`tests/test_p2_03_review.py`、`docs/v4/status/P2-03.md` |
| P2-04 | 统一独立重建与经济审查契约 | 完成显式 `model_applicability`、`falsification_conditions`、`value_range`/`downside`/`economic_review_contract`、review 严格契约/版本绑定/失效标记、builder 与 tool 双审计；三家公司真实联网临时库验证 | `tests/test_p2_04.py`、`docs/v4/status/P2-04.md`、`docs/v4/status/P2-04-three-companies-validation.json` |

## 2. 模型变更说明（历史事实与预测假设分离）

公式版本：`vip-model-2-p2`；政策版本：`nwc-map-1`、`cash-policy-1`、`buyback-policy-1`、`valuation-policy-1`、`financing-policy-1`。未提供新政策字段的旧 V2.1 输入保持原数值行为（历史 fixtures 8 位小数回归通过）；新字段是显式政策选择，不用于拟合历史报告数字。

### F-01 非经营收益现金化
- 可选逐年拆分：`cash_interest_income`（税前、现金收付）、`dividend_received`（现金增加、投资账面减少、不重复计利润）、`equity_method_income` / `fair_value_change`（税前非现金，投资账面毛额滚动）、`disposal_gain` + `disposal_proceeds`（收益入利润、现金对价收现、账面移除 proceeds−gain）。显式现金税 `non_operating_tax_paid = 非经营税前收益 × 税率`；`non_operating_cash_flow = 现金利息 + 收到分红 + 处置对价 − 显式现金税`；投资账面滚动 `Δinvestments = equity_method_income + fair_value_change − dividend_received − (proceeds − gain)`。使用拆分字段且同时给旧 `investment_income` 时必须等于拆分税前合计。

### F-02 动态经营/受限现金
- `cash_policy` 按成本月数滚动经营现金、受限现金可固定或按成本月数；`FCFF = NOPAT + D&A − capex − ΔNWC − Δoperating_cash − Δrestricted_cash`；`cash = excess_cash + operating_cash + restricted_cash` 且 `excess_cash ≥ 0`；终值 FCFF 扣除 `terminal_reserve_growth = g × (terminal operating_cash + restricted_cash)`。现金下限统一为 `max(minimum_cash, operating_cash + restricted_cash)`，`minimum_cash` 必须非负有限；低于下限阻断。

### F-05 营运资本分类
- `nwc_policy` 版本化经营/融资/非经营科目分类、逐科目 rationale 与带符号余额组件；基年 NWC 必须等于经营组件合计；预测年可全程使用组件（必须覆盖全部分类科目，禁止组件/比率混用）；负 NWC 反转（ΔNWC>0）产生带年份的现金流出警告；敏感性覆盖比率/组件缩放与分类重分类影响。

### F-03 退出估值互斥口径
- `parent_eps_pe`（默认旧模式）：末期归母 EPS × `exit_pe`，不另加净现金/投资/债务/少数股东桥，`bridge_added=false`。
- `operating_ev_bridge`：`exit_ev = terminal_fcff × exit_ev_fcff`；一次性加期末 `excess_cash + investments − debt − minority_equity − other_claims`；`exit_price = equity_value / 期末股数 ≥ 0`。模式互斥、要求 rationale；`parent_eps_pe` 禁止 `exit_ev_fcff`；`exit_valuation` 固定说明文本与键集合由两路审计核对。

### F-04 动态回购与股数
- `buyback_policy`：`cash_floor = max(minimum_cash, op+res)`，`available = max(0, cash_before_buyback − cash_floor)`，`buyback_actual = min(年度意愿, available × max_fraction_of_free_cash)`；价格路径为明确固定价或 `prior_eps_pe`（首年 base_eps，之后上一期 EPS，无循环）；`weighted_average_shares = 期初股数 − 回购股数 × (1 − timing_fraction)`（0=年初、1=年末），区分加权/期末、累计注销 `cancelled_shares` 与累计库存 `treasury_shares`，满足股数减少 = 注销 + 库存；政策模式 EPS/每股分红用加权平均股数。零回购时允许 prior EPS≤0 且 `buyback_price_used=0`；正回购遇 prior EPS≤0 拒绝。

### F-06 终值收敛
- `g/ROIC` 再投资、`0≤g<ROIC`、`0≤g<WACC<1`；可选 `terminal.convergence_check` 布尔：为 true 时要求 `g ≤ 显性期最后一年收入增速` 且 `终端再投资率 ≤ 0.5` 与 `≤ max(显性末期再投资率,0)+0.25`；输出 `terminal_diagnostics`（显性/终端增长、收敛标志、终端/显性再投资率、终值占 EV、终端储备增长）；终值占比 >60% 警告，非收敛增长（未启用 check 时）警告；敏感性表逐格披露终值占比并扣除动态现金终值储备增长。

### F-07 风险、流动性与压力
- `financing_policy` 强制 `allow_new_debt` / `max_annual_debt_increase`；情景共享 base/bridge/price/units/required_return/margin/minimum_cash/terminal/wacc/exit_pe 与 cash/nwc/valuation/buyback 政策；情景 `financing_policy` 必须至少与基准同等严格（有效债务上限口径），并需 `financing_policy.<scenario>` provenance。压力情景逐年不得优于基准（量/价/毛利率、税率/利率/capex、DA/payout/buyback/debt_change、非经营损益/现金、NWC 强度/组件；同 NWC 投影方法）。输出 `stress_diagnostics` 并明确压力测试不是最大可能损失保证。

### F-08 时点与桥接
- 预测年严格为 `base_year+1..base_year+10`（基准年不作为未来第一年）；基年桥接逐项归属；`parent_eps_pe` 不加桥，`operating_ev_bridge` 仅在期末加一次；两路审计重建/核对全表与桥接。

### 独立重建与审计（统一方法）
- `src/vip/v3/independent.py`：Decimal 独立报表重建与倒推贴现，校验公式/政策/诊断/退出估值/桥接/警告/结果与行键集合，结果比较容差 `abs(a−b) ≤ 1e-8 × max(1,|a|,|b|)`。
- `src/vip/audit.py`：第二路径逐年报表/估值对账（`audit_model`），相同容差与键集合约束，核对精确退出 note/IRR/桥接项。
- `pipeline.compute/evaluate` 同时输出 `independent_audit` 与 `arithmetic_audit`；`build_case` 与 `run_financial_model` 也运行两路；legacy V2.1 入口拒绝 P2-03 新政策字段/收敛检查，防止绕过。

### 新旧估值差异原因（不为匹配旧结果调参）
1. 旧模型无新政策时数值不变；历史 V2.0/V2.1 回归通过。
2. 启用 `operating_ev_bridge` 与 `parent_eps_pe` 是不同退出估值口径，不能要求相同数字；PV DCF 企业价值/股权价值 vs 退出价分别披露。
3. F-01 改变非经营收益/现金/投资账面；F-02 改变 FCFF 与终值储备；F-04 改变股数、加权 EPS、现金与权益；现金下限改变回购可用资金；F-06 收敛护栏只拒绝不收敛/不可行输入，不制造预测精度。
4. 旧审计只核对部分字段且容差较宽；新两路统一容差与逐项重建会拒绝旧路径可漏过的篡改。

## 3. 独立审查与修复记录

- P2-02：独立子代理审查 12 项（High/Medium）全部修复（受限现金入 FCFF/终值、组件敏感性、总现金下限口径、完整重写第二路径审计、政策/警示/版本元数据核对、Non-op 毛额+显式税、负 EV/terminal_share None、场景政策一致性与 provenance、build_case 组件 NWC、组件/比率禁止混用、可选 legacy 字段、独立容差/校验对齐）。
- P2-03：独立子代理审查 13 项（4 Major/若干 Minor）全部修复（补齐 wacc/terminal/exit_pe 场景一致性、压力情景税率/利率/capex/DA/非经营/payout/buyback/debt 方向约束与诊断、回购现金下限不得侵占 op/res、minimum_cash 非负有限、融资政策有效上限与情景 provenance/builder 语法、两路审计键集合/容差/说明文本一致化、valuation_policy version 必填、builder exit_pe/旧 buyback_price/零回购 prior EPS、折现率/终值/退出假设 provenance、收敛再投资护栏、legacy 入口拒绝新政策、测试缺口修复）。
- P2-04：独立子代理审查 13 项（3 Major/若干 Minor）全部修复（英文金融/重组单复数与补充词、否定作用域、中文良性复合词/占位符、三家企业验证时点/价格/cutoff 修正与完整 assumptions/中间值/source fact IDs/fallback 详情、状态范围与数据缺口显式化、review_context 绑定独立重建/audit/数据版本、legacy review 显式 `LEGACY_UNBOUND` 标记与警告、economic contract `certification_note` 消除字段语义冲突、review 键白名单与 judgment 类型校验、build_case 拒绝 NOT_APPLICABLE、engine.decide 纳入适用性门、测试补齐）。
- 修复均经重新运行全量离线测试验证；未删除测试提高通过率；P2-01 中 F-04 预期失败测试原有自相矛盾断言（cancellation=0.5 下要求 treasury>cancelled、timing=0.5 下要求 weighted<ending）已按 F-04 语义修正并在 P2-03 报告说明。

## 4. 三家企业验证结果（真实联网，临时 Schema v2 库）

证据：`docs/v4/status/P2-04-three-companies-validation.json`（`live_requests: true`、`mock_data: false`、已脱敏）。
- 标的：300750.SZ 宁德时代、600519.SH 贵州茅台、000333.SZ 美的集团；三家均声明为非金融经营企业，`model_applicability.status = APPLICABLE`。
- 时间：cutoff `2026-12-18`；使用截止日前已披露的 2025-12-31 年报 facts 作为历史实际；2026 年基准为显式 illustrative one-year bridge（公式、输入与中间值均在 JSON `assumptions.base_2026e_bridge` 记录）；估值日期 `2026-12-31`、`year_end_approximation`（13 天）；行情窗口 `2026-12-14..2026-12-18`，三家均取得 `2026-12-18` 收盘价（CATL 205.30、Moutai 1516.44、Midea 93.30 CNY）；Eastmoney 行情主机连接失败，按披露回退 Tencent（`fallback_used: true` 与 `fallback_errors` 已记录）。
- 假设：wacc 9%、parent exit_pe 15、operating exit_ev_fcff 10、required_return 12%、margin 25%、minimum_cash=5%×2026e 现金、cash_policy 1 个月经营现金、financing_policy allow_new_debt true/max 0、终值 g 2%/增量 ROIC 12%/convergence_check true；capex/DA/NWC/税率/利率/分红/少数股东及压力覆盖逐项记录；每家公司有特定证伪条件。
- 结果（illustrative，不构成投资建议）：
  | 公司 | 适用性 | per_share (bear/base/bull/stress) | operating_ev_bridge exit value (bear/base/bull/stress) | 压力相对基准下行代理 | pipeline 结果 |
  |---|---|---|---|---|---|
  | 300750.SZ 宁德时代 | APPLICABLE | 281.08 / 392.43 / 469.99 / 191.95 | 343.64 / 505.18 / 619.36 / 217.64 | -51.1% | DEFER；source/economic UNKNOWN；缺 eps_basis_shares |
  | 600519.SH 贵州茅台 | APPLICABLE | 869.11 / 1287.40 / 1582.57 / 572.17 | 1135.28 / 1738.28 / 2170.03 / 729.23 | -55.6% | DEFER；source/economic UNKNOWN；缺 eps_basis_shares |
  | 000333.SZ 美的集团 | APPLICABLE | 65.49 / 93.71 / 114.08 / 37.75 | 86.28 / 125.73 / 154.58 / 47.76 | -59.7% | DEFER；source/economic UNKNOWN；缺 eps_basis_shares；base/bull 终值占比>60% 警告 |
- 校验：两种退出模式 × 四情景的 engine forecast、Decimal `reconstruct`、`audit_model` 均 PASS；`validate_scenario_policies`、`validate_stress` 均 PASS；完整 `pipeline.evaluate` 均实际运行并输出 `model_applicability`、`value_range`、`downside`、`economic_review_contract`、双审计与压力诊断；`decision.action=DEFER`。
- 数据限制：三家公司均缺 `eps_basis_shares`（会计 balance PASS，EPS consistency UNKNOWN），missing_p2 分别 CATL 4、Moutai 25、Midea 5，保持 UNKNOWN；`data_status.status=PARTIAL_MISSING_CORE`；`overall_status=PASS` 的 `status_scope` 明确限定仅代表模型适用性/算术/双审计/压力契约/pipeline 执行完成，不代表来源/经济审查通过或完整数据；临时库 `database.check` PASS（schema 2、integrity ok、哈希无 mismatch）。

## 5. 实际测试与日志

- 系统 Python 3.14.4（无 pypdf）：
  - 命令：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`
  - 结果：退出码 0，**Ran 325 tests，OK（1 skipped 可选 PDF）**
  - 日志：`docs/v4/status/P2-test-log-system-no-pypdf.txt`
- 隔离 venv（Python 3.14.4 + pypdf 7.4.2）：
  - 命令：`<isolated-test-venv>/bin/python -m unittest discover -s tests -v`
  - 结果：退出码 0，**Ran 325 tests，OK（0 skipped）**
  - 日志：`docs/v4/status/P2-test-log-venv-pypdf.txt`
- 新增/增强测试：P2-01 历史回归 + 缺陷预期、P2-02 F-01/02/05 与审查强化、P2-03 F-03/04/06/07/08 经济逻辑与审查强化、P2-04 适用性/证伪/审查契约/双审计/失效/三公司证据；既有测试全部保留并通过；离线测试使用临时数据库，无真实用户库写入；联网验证结果与模拟/离线结果分开记录于证据 JSON。

## 6. Git 变更摘要

- P2-01：`tests/fixtures/v2_regression/*`（4 个 fixture）、`tests/test_p2_01_regression.py`、`docs/v4/status/P2-01.md`。
- P2-02：`src/vip/{engine,analytics,audit,build_case,legacy_run}.py`、`src/vip/v3/{independent,pipeline}.py`、`tests/test_p2_02_finance.py`、`tests/test_p2_02_review.py`、`tests/test_p2_01_regression.py`、报告/状态。
- P2-03：`src/vip/{engine,analytics,audit,build_case,legacy_run}.py`、`src/vip/v3/{independent,pipeline}.py`、`tests/test_p2_03_finance.py`、`tests/test_p2_03_review.py`、`tests/test_build_case.py`、`tests/test_p2_01_regression.py`、Skill model-contract/case-review 文档、报告/状态/CHANGELOG。
- P2-04：`src/vip/v3/{pipeline,tools}.py`、`src/vip/{build_case,engine}.py`、`examples/*.json`、`src/vip/data/v3_case.json`、`tests/test_p2_04.py`、Skill docs、`docs/v4/status/P2-04.md`、`P2-04-three-companies-validation.json`、报告/状态/CHANGELOG。
- 阶段收尾：`docs/v4/status/P2-STAGE-REPORT.md`、两份实际测试日志、状态/CHANGELOG/README 更新。
- 变更全文见 `git diff d2cba6a..HEAD --stat` 与各提交 diff；无数据库/密钥/本地持仓/私人研究进入 Git。

## 7. 已知限制与安全确认

- 模型仍为简化非金融持续经营企业年末口径十年四情景模型：不覆盖银行/保险/证券/信托/重组/复杂金融工具；`other_claims` 无滚动假设；回购不模拟增发或库存股再出售；未实现任意精确日期估值（仅年末或 ≤31 天近似）；终值收敛再投资护栏为建模可行性检查，不是预测定理；审计验证算术与政策重建，不认证经济假设或数据语义。
- 三家企业验证使用 illustrative 假设与 2026e 显式 bridge，不能当作真实研究报告、估值结论或收益证据；缺失字段保持 UNKNOWN，pipeline 决策 DEFER。
- 安全与授权确认：未修改或触碰真实用户数据库（所有测试与联网验证均使用 `tempfile` 临时 SQLite 并清理）；未自动交易；未绕过访问限制；未引入付费数据/付费服务；未将密钥、本地持仓、数据库或私人研究提交到 Git；未 delete/reset/force push/push；未删除测试或降低验收标准；P2 完成后停止，不进入 P3。最高投资原则继续适用：模糊的正确好过精确的错误；严谨计算不等于准确预测。
