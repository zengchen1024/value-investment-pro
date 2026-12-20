# P2 补修报告（公式版本 `vip-model-2-p2-1`）

日期：2026-12-20。范围：P2 主体独立审查后授权的五项补修；未启动 P3，未 push，未触碰默认用户数据库。

## 1. 补修需求与实现

1. **结构化模型适用性**：`model_applicability` 要求 `company_type` 与 `operating_status` 两个结构化声明（如 `non_financial_operating` + `going_concern` 或中文等价规范值）；仅 `industry` 自由文本、任意字符串、占位符、否定语义（`not restructuring`、`non-restructuring`、`not a bank`、`非破产`、`going_concern_and_not_restructuring`）返回 `UNKNOWN`；嵌入金融/重组描述（`bank_holding`、`insurance_company`、`securities_firm`、`financial_company`、`investment_bank`、`金融控股`、`商业银行`、`重大资产重组`、`公司重组`、`financially_distressed_company`、`cease_going_concern_company`）返回 `NOT_APPLICABLE`；结构化声明适用但 `industry` 含正向金融/重组冲突项时保守返回 `NOT_APPLICABLE`。`NOT_APPLICABLE` 阻断 compute/evaluate/build_case，`UNKNOWN` 进入 gate 并使决策 DEFER。
2. **负经营利润率与结构化生存风险**：`ebit_margin` 允许合理负值（下限 `-2.0`，恢复路径可翻译为 VALUED）；融资约束、流动性不足、负终值 FCFF、亏损退出（parent EPS<0）、负经营退出价值均返回 `status='SURVIVAL_RISK'` 与结构化 `survival_risk`（trigger/year/message/valuation_withheld/required_model/cash/required_cash_floor/shortfall/融资与终值字段），保留政策与触发前/触发年计算行，估值、退出价格/估值、IRR、买卖上限、终值诊断置 `null` 并追加生存风险 warning；不再伪造可行估值或抛出笼统错误。管线新增 `solvency` gate（FAIL → DEFER）、`survival_scenarios`、区间/downside 置空和明确提示；`sensitivity` 对生存风险不生成数值；两套独立审计（Decimal 重建与算术核对）独立复算并校验生存分支、消息、版本与政策披露。
3. **综合压力**：保留经营压力模型；新增 `analytics.combined_stress`（别名 `stress_sensitivity`），复用 `sensitivity()` 叠加 WACC 上升（`wacc_shocks`）与退出倍数收缩（`exit_multiple_factors`），前置校验冲击后 WACC 必须大于终值增长且小于 1；经营压力结果非 VALUED 时返回结构化 `SURVIVAL_RISK`、不生成数值；`pipeline.evaluate` 输出 `combined_stress`。
4. **EPS 加权股数与分红股数**：每行新增 `dividend_shares` 与 `dividend_timing`；`buyback_policy` 支持 `dividend_timing='year_end'`（默认，使用期末股数）或 `'year_start'`（使用期初股数）；`dividend_per_share = dividend / dividend_shares`，EPS 继续使用 `weighted_average_shares`（政策模式）或期末股数（legacy）。两套审计校验行字段、政策 `dividend_timing` 披露并独立重建。
5. **证据绑定**：`materialize` bundle 输出 `fact_index`；`baseline_provenance` 的 `actual` 必须绑定归档事实/价格 ID 且数值一致（`price` 与直接 base/bridge 指标），`actual` 不得用于无直接归档指标的其他键；`derived` 必须有 `derivation` 且 `inputs` 为 `evidence_ids` 子集并属于来源快照；新增 `forecast_provenance` 按 bear/base/bull/stress 覆盖全部 21 个规范预测变量（拆分非经营现金流、`minority_profit`/`minority_dividend` 独立假设、`buyback_price` 等；保留明确别名），每条记录要求 variable/variables、path/range、来源快照内 `evidence_ids`、`rationale`、`counterarguments`、`falsification_conditions`；缺失/畸形报告于 `missing_forecast_provenance` 并阻断经济 PASS。`build_case` 严格校验类型/别名/覆盖/来源绑定/归档数值与 derived 子集，支持生存场景不崩溃并在摘要保留结构化状态。引擎与两套审计版本同步为 `vip-model-2-p2-1`。

## 2. 独立子代理审查与修复

独立审查提出 13 项（1 BLOCKER、7 MAJOR、5 MINOR），全部处理并回归测试：

| # | 级别 | 问题 | 修复 |
|---|---|---|---|
| 1 | BLOCKER | VALUED 警告顺序（增长警告早于终值占比）与两套审计不一致 | 引擎 VALUED 顺序改为 nwc→终值占比→增长；新增顺序回归测试，两套审计通过 |
| 2 | MAJOR | 独立重建生存分支未校验公式版本与政策披露 | 新增公共政策披露校验器，在分支前强制公式版本、NWC/现金/回购/估值/融资政策披露；新增生存篡改测试 |
| 3 | MAJOR | 独立重建 VALUED 政策未比较 `dividend_timing` | 政策披露与二次检查均加入 `dividend_timing` 比较；新增篡改测试 |
| 4 | MAJOR | `build_case` 遇生存场景访问 `valuation` 崩溃 | 按 status 记录 `forecast_check`、保留生存 warning、仅可行场景排序；新增融资约束生存 builder 测试 |
| 5 | MAJOR | 派生输入未强制属于 `evidence_ids`，builder 仅警告 | pipeline 与 builder 均强制并报错；新增测试 |
| 6 | MAJOR | 价格/实际值未与归档事实比对；builder 指标解析未优先 fact_index | pipeline 比对价格数值；builder 优先 `fact_index` ID、校验实际值与归档事实并报错；新增测试 |
| 7 | MAJOR | builder `forecast_provenance` 校验过浅 | 强制变量白名单/别名/全部覆盖/列表类型/来源绑定/嵌套变量拒绝；新增测试 |
| 8 | MAJOR | 嵌入式金融/困境描述漏判 | 扩展 token 与正向/否定扫描；新增测试 |
| 9 | MAJOR | 否定困境语义误判 NOT_APPLICABLE；冲突 industry 未阻断 | 否定感知扫描返回 UNKNOWN；结构化适用时正向冲突 industry 返回 NOT_APPLICABLE；新增测试 |
| 10 | MINOR | 别名缺拆分驱动与 `buyback_price`；嵌套变量 TypeError；少数股东利润/分红混同 | 拆分 `minority_profit`/`minority_dividend` 及拆分非经营字段为独立变量，补别名，嵌套类型校验；新增测试并更新示例与验证脚本 |
| 11 | MINOR | 综合压力未前置校验异常 WACC | `combined_stress` 明确校验 `growth < wacc < 1` 并报 `invalid WACC`；新增测试 |
| 12 | MINOR | 生存消息未独立校验（经复验现有代码已校验） | 明确新增 message 篡改回归测试，两套审计均捕获 |
| 13 | MINOR | 过时 warning 与文档 | 更新 `evaluate` warning 文本；同步 model-contract、v3-case-and-review、README、CHANGELOG、状态报告 |

## 3. 验证结果

- 全量离线测试：系统 Python 3.14.4（无 pypdf）`Ran 347 tests ... OK (skipped=1)`；隔离 venv（pypdf 7.4.2）`Ran 347 tests ... OK`。日志：`docs/v4/status/P2-corrections-test-log-system-no-pypdf.txt`、`P2-corrections-test-log-venv-pypdf.txt`。新增 `tests/test_p2_corrections.py` 22 项；未删除测试提高通过率。
- 三家企业真实联网临时库验证（宁德时代 `300750.SZ`、贵州茅台 `600519.SH`、美的集团 `000333.SZ`；cutoff 2026-12-18，实际期 2025-12-31，2026 年末显式 illustrative bridge，2026-12-18 价格含披露的 Eastmoney 失败后 Tencent 回退）已用当前代码重跑并更新 `docs/v4/status/P2-04-three-companies-validation.json`：三家 `overall_status=PASS`、`model_applicability=APPLICABLE`、两种退出模式双审计/压力/综合压力/完整 pipeline.evaluate 全部通过；`missing_baseline_provenance=[]`、`missing_forecast_provenance=[]`；缺失 `eps_basis_shares` 保持 UNKNOWN，source/economic=UNKNOWN，decision=DEFER，数据库 schema 2 临时库检查 PASS。数值为演示性假设下的条件模型输出，不构成投资建议。
- 证据 JSON 已脱敏（无本地路径/临时路径），临时库运行，未触碰真实用户数据库；未 push。

## 4. 已知边界

- 结构化适用性仍是确定性词法/声明门禁，不替代会计语义审查；未知声明保持 UNKNOWN。
- 生存风险仅表示当前十年 FCFF 经营模型在该假设下不可行，不构成违约概率或清算估值；需另建融资/重整/清算模型。
- 综合压力为条件压力诊断，不是最大损失保证。
- 预测假设覆盖 21 个规范变量，其中当前未使用的拆分项需显式记录零/未使用假设及证据，不能省略。
