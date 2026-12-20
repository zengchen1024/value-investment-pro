# 阶段报告：P1 补修（独立审查修复与接口/快照/口径/字段补全）

日期：2026-12-20
分支：`dev`
起始HEAD：`2f33c31`（P1 统一阶段报告提交）
本次提交：见 `git log -1`（P1 补修独立提交）
范围：响应用户授权的 P1 补修四项要求，并完成独立子代理审查、修复与回归测试。未修改财务模型/估值/决策规则（P2 从下一任务开始）；未触碰真实用户数据库；未 push；未进入 P2/P3。

## 1. 四项要求与实现

| 要求 | 完成情况 | 证据 |
|---|---|---|
| 1. 向 CLI/MCP 开放明确的数据刷新、缓存及离线模式，保持旧接口兼容 | 完成 | `get_company_profile`/`get_financial_statements`/`get_stock_price`/`get_announcements`/`download_filing`/`collect_company`/`download_recent_reports`/`get_market_universe`/`collect_optional_tushare` 在 MCP schema 新增可选 `refresh`/`offline`（默认 false，旧调用无需修改）；CLI `vip call TOOL ARGS.json [--refresh|--offline]` 同名显式开关；`refresh` 强制重取，`offline` 仅用已归档字节且不触网，二者互斥 fail-closed；结果增加 `data_mode` 与既有 `cached`/`served_from_archive` 标志。共享 CNINFO stock-list 缓存；CNINFO/东方财富/Tushare 缓存先校验再复用，坏 JSON 缓存普通模式重取、离线模式明确报错；旧 `RPT_DMSK_FN_INCOME/CASHFLOW` 归档 URL 可离线复用并披露 `legacy_archive_reused`（`refresh=true` 可取新详细字段）；Tushare 支持 cache/offline/refresh 且离线无需 token。`tests/test_p1_corrections.py`、`tests/test_p1_corrections_review.py` |
| 2. 区分首次/最近获取时间，持久化正式研究快照及事实ID，旧研究不受后续修订影响；Schema变更用既有迁移机制，仅测试库演练 | 完成 | Schema v2（`CURRENT_SCHEMA_VERSION=2`，迁移链 `0->1->2` / `1->2`）：新增 `raw_observations(raw_id,first_retrieved,last_retrieved,first_retrieved_quality)`、`snapshots`、`snapshot_facts`、`run_snapshots`；`Store.save` 保留首次时间与质量标记（新库 `exact`；旧库迁移回填 `inferred_from_last_retrieved` 诚实标注），更新最近观测时间；`data.snapshot` 规范事实表示（去除易变获取时间）使 live/persisted bundle digest 一致，`snapshot_content_id` 可由 body 重算；`persist=true`/`pipeline.materialize` 正式研究自动持久化快照、精确 fact IDs 与 run→snapshot 绑定；`pipeline.compute`/`compare_opportunities`/alternative runs 均优先按持久化 snapshot 计算，review 绑定不因后续同发布日修订失效；旧 v0/v1 库仍可运行研究（不自动迁移、不持久化快照，`snapshot_persisted=false`）；`vip db migrate` 仅测试库演练（含失败注入回滚、备份、check、v1→v2 迁移）。证据：`tests/test_p1_corrections.py`、`tests/test_p1_corrections_review.py`、`docs/v4/DB-MIGRATION.md` |
| 3. 补齐毛利率、净利率及基年数据会计口径兼容检查，不能机械比较 scope 字符串 | 完成 | `data._scope_semantics` 解析 consolidated/parent/standalone 与 flow_ytd/flow_annual/point_in_time（含 `合并资产负债表`、`合并利润表`、`母公司报表` 等中文标签）；毛利率要求 consolidated 同 flow basis；净利率允许 consolidated 收入与 parent 归母利润组合但拒绝 balance/unknown；EPS 一致性/基年事实按语义角色校验并跨科目检查 flow basis 一致（混用 ytd/annual 报错）；balance 身份检查接受语义等价 scope；`pipeline.materialize` 将基年 scope 兼容错误写入 bundle errors；对应 margin anomaly（`gross_margin_scope_incompatible`/`net_margin_scope_incompatible`）。证据：`tests/test_p1_corrections.py`、`tests/test_p1_corrections_review.py` |
| 4. 按 P2 财务模型实际需要补充关键财务字段，缺失保持 UNKNOWN | 完成 | 东方财富映射切至详细报表并扩展（`MAPPING_VERSION='eastmoney-map-3'`）：income（利息收支、投资收益、权益法披露子项、公允价值变动、处置收益、所得税、少数股东损益、费用等）、balance（货币资金、营运资本科目、债务/租赁/合同负债/递延收益/递延税/预计负债、固定资产/在建工程/无形/商誉/使用权、长期股权投资、交易性及非流动金融资产、持有至到期投资、总资产/负债/权益等）、cashflow（经营/投资/筹资明细、取得投资收益收到现金、收回/支付投资、分配股利利润或偿付利息支付现金、借款/债券、期初/期末现金等价物、汇率影响等）；修复 `END_CCE` 映射（不再误用 `END_CCE_BALANCE` 占位值）；`INVEST_JOINT_INCOME` 明确为 `equity_method_income_disclosed` 子项，`ASSIGN_DIVIDEND_PORFIT` 明确为 `dividends_and_interest_paid`；`data.metrics` 公式版本 `vip-metrics-2`，输出 `missing_p2`，其中 `restricted_cash`、`depreciation_amortization` 等不可得字段始终显式 UNKNOWN 而非零。真实联网探测 300750.SZ（临时库）：三表详细映射成功（income/balance/cashflow 175/350/194 facts），`ending_cash_equivalents=333.397571 CNY_bn` 与 `beginning+cash_equivalent_increase` 一致，balance PASS，`missing_p2` 3 项明确列出（`held_to_maturity_investments`、`restricted_cash`、`depreciation_amortization`）。证据：`tests/test_p1_corrections.py`、`docs/v4/status/P1-corrections-live-check.json` |

## 2. 独立子代理审查与修复

独立子代理审查 P1 补修后提出 16 项问题，均已逐项修复并加入回归测试（`tests/test_p1_corrections_review.py` 11 项；另更新/新增 P1 补修测试共 23 项）：

1. `END_CCE_BALANCE` 是占位/标志字段，误映射为期末现金；改为 `END_CCE`，live 300750 2026-09-30 得 333.397571 CNY_bn，与期初+净增加一致；回归测试使用真实形态字段并断言恒等式。
2. live 快照 facts 含获取时间而持久化剥离导致 pinned bundle digest 变化、review 失效；统一去除易变时间字段并规范排序，live/persisted facts、digest 与 review 绑定一致并测试。
3. `evaluate` alternative runs 从 live 数据重算；`run_snapshot` 强制校验 stored result snapshot_id 与 `run_snapshots` 绑定并传 pinned snapshot，`compare_opportunities` 复用；新增同发布日修订后评估 alternative 回归。
4. legacy v0/v1 研究因强制持久化快照失败；`materialize` 在 schema<2 时跳过持久化但保留研究/审查流程并测试，文档明确旧库需显式迁移才能持久化快照。
5. 切换详细报表后旧 `RPT_DMSK_FN_*` 归档离线不可复用；`REPORT_ALIASES` 支持旧报告名缓存复用并披露 `legacy_archive_reused`，`refresh=true` 可重取详细报表；新增离线复用回归。
6. P2 字段语义/版本：权益法子项改名 `equity_method_income_disclosed` 并在文档说明其为 `investment_income` 子集；`dividends_and_interest_paid` 改名避免误称纯股利；`MAPPING_VERSION` 升为 `eastmoney-map-3`，`SELECTION_POLICY_VERSION` 升为 `published_date_latest_v2`；测试 fixture 改为真实包含关系（子项 < 总投资收益）。
7. P2 字段不完整：补充可用科目并纳入 `P2_FINANCIAL_FIELDS`/单位/scope 校验；`restricted_cash`、`depreciation_amortization` 作为不可得字段固定出现在 `missing_p2`（UNKNOWN）；`data.metrics` 公式版本 `vip-metrics-2`。
8. 基年跨科目 flow basis 混用与余额机械 scope 比较未捕获：新增 flow basis 一致性检查、中文 scope 解析、语义 balance 兼容与混合 basis 测试。
9. `database.check` 对合法 JSON 但非对象/畸形 facts snapshot body 崩溃：增加类型/字段校验并转为 mismatch，测试 `[]` body。
10. 持久化 snapshot 未重算内容 ID、未与 `facts` 表交叉校验：`snapshot_content_id` 纳入 save/load/check，`snapshot_facts` 与归档 facts 逐项对照；新增一致篡改回归。
11. v2 数据库缺少 `raw_observations` 时 `facts()` 静默丢数据：改 LEFT JOIN 并抛 `ArchiveIntegrityError`，测试删除观测行。
12. Tushare 未支持 cache/offline/refresh：实现缓存校验、离线不读取 token/不触网、refresh 强制请求与 data_mode/served_from_archive 标志；文档明确可选 Tushare 映射仍仅核心字段、P2 字段缺失保持 UNKNOWN。
13. CNINFO 缓存问题：stock-list 共享规范化缓存键（profile/filings/universe 互通）；stock_list/market_universe/filing_index 缓存/响应均校验 JSON 结构，损坏缓存普通模式重取、离线明确报错；新增测试。
14. 迁移回填首次时间可能被当作真实首次：`raw_observations.first_retrieved_quality` 区分 `exact` 与 `inferred_from_last_retrieved`，文档/测试明确旧库首次时间不可精确还原；`db check` 对 legacy_v1 增加迁移警告。
15. 文档/Schema 版本滞后：更新 README、QUICKSTART_CN、`docs/v4/DB-MIGRATION.md`、`ADR-007-DATABASE-LIFECYCLE.md`、Skill `v3-data-pipeline.md`、CHANGELOG 到 schema v2 / 新表 / 迁移链 / 恢复状态 / data modes / P2 fields。
16. 测试缺口：补齐 pinned digest/review、alternative pinning、legacy v0/v1 research、旧报告名离线缓存、malformed JSON、混合 flow basis、中文 scope、损坏 snapshot/内容 ID/缺失观测、END_CCE 真实形态等回归；修正原 tautology 断言并增加迁移前后真实哈希不变验证。

## 3. 实际测试

- 命令：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`
- 结果：退出码 0，Ran 237 tests，OK（系统无 pypdf 时 1 项可选 PDF 测试 skip；venv pypdf 7.4.2 于最终 P2 阶段日志再跑无 skip）。
- 真实联网小样本（临时库，已删除）：300750.SZ 详细三表；`docs/v4/status/P1-corrections-live-check.json`；`database_check=PASS`。
- 离线测试与联网验收分开：单测全部 mock/临时库；live 小样本单独记录。

## 4. 数据安全、迁移与限制

- 未打开/修改真实用户数据库；所有迁移/备份/恢复仅在临时测试库副本演练；schema v2 新表只在新建库或显式 `vip db migrate` 时加入，旧 v0/v1 保持可读写不自动迁移。
- 旧库迁移首次获取时间只能推断并带 `first_retrieved_quality='inferred_from_last_retrieved'`；旧版简化收入/现金流归档缺少 P2 新字段，复用时 `missing_p2` 显式列 UNKNOWN，`refresh=true` 可获取详细报表。
- 未修改财务模型/估值/决策；未引入付费服务；未 push。下一步按授权进入 P2-01..P2-04，不进入 P3。

## 5. 结论

**PASS**（P1 补修范围）：四项补修完成并经独立审查 16 项问题全部修复，237 项离线测试通过，schema v2 迁移/快照/离线模式/语义 scope/P2 字段均有回归与证据。
