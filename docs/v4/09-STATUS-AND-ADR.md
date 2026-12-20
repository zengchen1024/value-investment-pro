
- 2026-12-20：P2-04 完成并提交（`git log -1`）：`model_applicability` 显式判定（非金融经营/金融与重组/未声明占位符，中文英文单复数否定作用域与良性复合词处理），NOT_APPLICABLE 阻断 compute/evaluate/build_case，UNKNOWN 进入 gates/warnings 并阻止 BUY；`falsification_conditions` 校验/输出/builder 支持；`value_range`/`downside`/`economic_review_contract`/`review_state` 输出；review 严格键与 judgment 类型检查、经济 PASS 四重契约、`review_context` 绑定 engine/独立重建/audit/数据版本并使旧格式/过期 review 显式失效；`engine.decide` 纳入适用性门；`build_case` 双审计与示例契约字段。三家企业（宁德时代/贵州茅台/美的集团）真实联网临时库验证：修正 cutoff 2026-12-18、2026-12-18 价格（Eastmoney 失败按披露回退 Tencent）、2026 年末显式 illustrative bridge、双退出模式/双审计/压力契约/完整 pipeline.evaluate 全部通过；缺失 eps_basis_shares 保持 UNKNOWN、source/economic=UNKNOWN、decision DEFER、数据状态 PARTIAL_MISSING_CORE；证据 JSON 脱敏。独立子代理审查 13 项全部修复；报告 `docs/v4/status/P2-04.md`；全量 325 项（1 项可选 PDF skip）通过。随后生成 P2 统一交付并停止（不进入 P3）。# 进度、设计决策及阶段报告

- 2026-12-20：P3-02 完成并提交（见 `git log -1`）：程序生成 233 字段/单位/表格/Markdown/manifest 与全量重算篡改校验；AI 叙事字段占位符插值并拒绝复制关键金额/禁止伪造 gate；独立反方 AI 审查/主研究者回应/复审绑定 case/bundle/result/evaluation/decision 哈希并自动失效、显式身份未认证限制、人工 register-review 仍仅本地 CLI；价值投资框架研究问题/证据/gates 无机械评分；结构化 assumptions 强制 provenance 与 research_questions evidence_ids 校验（完整 case 标记 legacy/non-canonical）；CLI/MCP 42 工具共享服务与 `vip research start` 单指令/暂停恢复；薄 Skill 与 workflow-and-report 文档；独立子代理审查 6 项（3 MAJOR/3 MINOR）全部修复并新增回归测试；三家企业真实联网临时 schema v3 库端到端验证全部 PASS（报告篡改校验通过、两轮反方审查、缺失 eps_basis_shares 保持 UNKNOWN、source/economic UNKNOWN、decision DEFER），证据 `docs/v4/status/P3-live-validation.json` 与 `P3-CATL-end-to-end-report.md`；全量离线测试系统（无 pypdf）与 venv（pypdf）各 379 项通过（系统 1 项可选 PDF skip）。P3 阶段完成，统一交付 `docs/v4/status/P3-STAGE-REPORT.md`、实际测试日志及 dev 源码 ZIP；停止，不进入 P4。

- 2026-12-20：P3-01 完成并提交：Schema v3（workflows/workflow_stages 追加式尝试含行 digest/artifacts 内容寻址）经既有迁移框架加入，legacy v0/v1/v2 保持兼容；`src/vip/v3/workflow.py` 实现 13 阶段持久化状态机、冻结快照、显式依赖失效、幂等重放、暂停/恢复与崩溃指针恢复、阶段/快照/产物完整性校验、版本/环境/模型标识记录；AI handoff 最低字段校验与人工审核冻结快照绑定；CLI `workflow`/`research` 与 MCP workflow 工具共享服务。独立子代理审查 12 项全部修复并新增回归测试；`tests/test_p3_01_workflow.py` 25 项通过，全量 377 项通过（系统 1 项可选 PDF skip）。报告 `docs/v4/status/P3-01.md`。

- 2026-12-20：P2 补修完成并提交（`vip-model-2-p2-1`）：结构化 `company_type`/`operating_status` 适用性门（任意/否定/占位符 UNKNOWN，嵌入金融/困境与冲突行业 NOT_APPLICABLE）；合理负 EBIT 利润率与结构化 `SURVIVAL_RISK`（流动性/融资/负终值/亏损退出，无伪造估值，双审计独立验证）；`combined_stress` 复用敏感性叠加 WACC 与退出倍数冲击；EPS 加权股数与 `dividend_shares`/`dividend_timing` 分离；基线 actual 值绑定、derived inputs 子集、21 变量 `forecast_provenance` 与经济 PASS 门禁；独立子代理审查 13 项全部修复并新增回归测试；系统（无 pypdf）与 venv（pypdf）各 347 项测试通过（1 项可选 PDF skip 仅系统环境）；三家企业真实联网临时库验证重跑全部 PASS 并更新脱敏 JSON；报告 `docs/v4/status/P2-CORRECTIONS.md` 及测试日志。P2 补修阶段结束，随后按授权进入 P3。

- 2026-12-20：P2 统一阶段交付完成（见 `git log -1`）：`docs/v4/status/P2-STAGE-REPORT.md` 汇总 P2-01～P2-04 目标/完成范围、F-01～F-08 模型变更与新旧估值差异解释、独立审查修复记录（P2-02 12 项、P2-03 13 项、P2-04 13 项）、三家企业真实临时库验证与数据限制、已知局限及安全确认；实际测试日志 `docs/v4/status/P2-test-log-system-no-pypdf.txt`（325 项 OK，1 项可选 PDF skip）与 `P2-test-log-venv-pypdf.txt`（325 项 OK，无跳过）；dev 源码 ZIP `value-investing-pro-dev-p2.zip` 由最终提交 HEAD 生成（不含数据库/密钥/本地持仓/私人研究）。P2 阶段结束，不进入 P3，未 push。
- 2026-12-20：P3 遗留补修完成并提交（`5abd7bb` 反方有效性/未解决重大 finding 门禁、`fd5c44f` 研究模式、`880f0a3` 中文报告显示与严格 manifest、`7446f73` 并发独占锁）：反方审查缺失/过期/身份未认证明确披露且未解决 CRITICAL/MAJOR 阻断积极行动，engine 必含 adv/positive gates；ordinary/deep/formal 模式区分，formal 必须独立人工审核且拒绝 allow_unreviewed，deep/formal 暂停 NEEDS_ADVERSARIAL_REVIEW 并自动恢复；中文报告显示亿元/亿股/元/股/百分比两位小数、内部精度与 manifest 重算标准不降，`display_unit` 严格校验，报告 schema v2/策略 `vip-report-2` 使旧报告失效重生成，占位符/复制金额变体防护；同一库工作流写操作 sidecar 独占锁并发明确拒绝，Store 路径规范化与空白库初始化竞态修复；每项独立子代理审查全部问题修复后提交（item3 3 MAJOR/2 MINOR，item4 1 MAJOR/5 MINOR）；全量系统/venv 测试日志与报告 `P3-CORRECTIONS-REPORT.md`、WorkBuddy 说明/配置/Skill ZIP、dev ZIP 交付；未进入 P4/P5，未 push，未触碰默认用户数据库。

## 当前状态
- 计划版本：V4.0 工程设计基线。
- 目标仓库：value-investment-pro / dev。
- 当前 HEAD：`dev` 分支 P3 及 P3 补修已完成（P0 加固 `106865c`，P1-01 `a7d0f3f`，P1-02 `532a414`，P1-03 `4f03a7e`，P1 统一报告 `2f33c31`，P2-01 `b3f2b9c`，P2-02 `98064e0`，P2-03 `a793e60`，P2-04 `5d477b3`，P2 统一报告 `9e2a696`，P2 补修 `4c42d0b`，P3-01 `22bb441`，P3-02 `ec710e8`，P3 补修反方门禁 `5abd7bb`、研究模式 `fd5c44f`、中文报告 `880f0a3`、并发锁 `7446f73`；最终文档/交付提交见 `git log -1`）。
- 当前任务：P1 补修、P2 及 P2 补修、P3-01、P3-02 与 P3 遗留补修（反方审查有效性/未解决重大 finding 门禁、普通/深度/正式行动研究模式、中文报告显示与严格 manifest、同一 workflow 并发安全、WorkBuddy 交付）已全部完成并提交；详细报告 `docs/v4/status/P3-CORRECTIONS-REPORT.md`、实际系统/venv 测试日志、WorkBuddy 安装说明与 MCP 配置示例、WorkBuddy Skill ZIP 与完整 dev 源码 ZIP 已交付；补修完成后停止，不进入 P4/P5，未执行非演示性企业深度研究，未 push。
- 已有实现：V3.0.0 核心业务模块已迁入可安装包 `src/vip/`（提供 `vip` 与 `vip-mcp`）；`scripts/` 保留为兼容包装；Skill 已独立到 `skills/value-investing-pro/`；配置优先级、stderr 日志、doctor 临时库/退出码基线已完成；`vip build-case` 配置传递与 `--offline` 语义已补修；版本语义（包 4.0.0.dev0 / API 3.0.0 / 模型 2.1.0 / MCP 协议会话协商 / Schema 当前 3，legacy 0/1/2）已明确；P0-03 新增 `src/vip/schema.py`、`src/vip/database.py`、`vip db status|check|backup|migrate|restore`、事务化迁移与自动验证备份、未知/未来 schema 拒绝、只读检查、离线测试入口与 CI 工作流；P0 加固将迁移/空库初始化验证移至提交前并强化 schema 外键/索引/异常对象与故障注入测试；P1-01 保留 Eastmoney 主源重试并增加披露的 Tencent 不复权 K 线回退、详细资产负债表股数/少数股东权益映射与三家真实数据验收；P1-02 完成归档复用/refresh、逻辑观测去重、确定性 snapshot_id/revision/superseded、raw 完整性错误传播与增量验收；P1-03 完成全期间指标、scope/unit/容差校验、evidence_meta、缺失与异常记录、vendor fact 绑定 PDF 数字匹配（EPS 保守 UNKNOWN）及真实验收。实际盘点见 `docs/v4/BASELINE-ACTUAL.md`，P0-01 已通过独立审查；P0-02/03 已由独立审查/测试覆盖，P1 各任务均经独立子代理审查并修复。
- 当前阻塞：P3 无阻塞。`push2his.eastmoney.com` 在本环境仍间歇性 `RemoteDisconnected`，已通过主源重试 + 披露的 Tencent 回退处理，三家验收中行情来源/raw 摘要如实记录；Tushare 无 token 未验证；`10-BASELINE.md` 所述 V2.1 历史 ZIP 不在当前仓库；本地环境只有 Python 3.14.4，声明最低 3.10 未在本地执行（CI 已配置 3.10/3.14）；默认路径既有 SQLite 文件未触碰，去留待负责人决定；P1 仅覆盖三家非金融企业小样本与有限分页公告，不构成全市场/语义认证。
- 用户待批准：P3 阶段审查/验收、P4 是否启动、默认路径历史冒烟 SQLite 文件的保留/清理、重大方法论/数据破坏/风险政策变更。

## 初始设计决策（建议随文档提交确认）
| ADR | 决策 | 理由/代价 |
|---|---|---|
| ADR-001 | 模块化单体，Skill 与核心包分离 | 低维护成本；暂不微服务 |
| ADR-002 | SQLite 本地优先、原始数据不可覆盖、快照版本化 | 可复用及追溯；需要迁移和备份 |
| ADR-003 | CLI/MCP 复用服务 | 多 Agent 兼容；需维护契约 |
| ADR-004 | 预测区间与证伪优先 | 防虚假精确；不提供保证 |
| ADR-005 | 数据、数学、经济审核及用户授权分离 | 关键不明时拒绝正式动作；可能更频繁 DEFER |
| ADR-006 | 先数据可靠再扩模型、再回测 | 控制变量；阶段性延迟新功能 |
| ADR-007 | SQLite Schema 版本化（当前 3、legacy 0/1/2）、显式事务化迁移、SQLite 在线备份+manifest、恢复不覆盖、`vip db` 不暴露 MCP | 数据安全与可回滚；legacy 需显式迁移；详见 `docs/v4/ADR-007-DATABASE-LIFECYCLE.md` |

新 ADR 模板：编号 / 日期 / 状态（Proposed/Accepted/Rejected/Superseded）/ 背景 / 选项 / 决策 / 理由与代价 / 影响 / 迁移和回滚 / 批准者。重大偏离不能只写结论。

## 阶段报告模板
建议文件 `docs/v4/status/P0-01.md` 等，每次追加而非覆盖历史。
```
# 阶段报告：<任务ID>
日期：
分支 / 起始HEAD / 结束HEAD：
目标与实际完成范围：
已完成需求（对应任务ID与证据）：
未完成/阻塞：
变更摘要（文件、原因）：
实际测试（命令、退出码、数量、失败、日志位置）：
联网结果（真实/模拟分开）：
数据及迁移（是否接触用户DB、备份、回滚）：
设计偏离 / ADR：
已知财务模型局限与风险：
下一任务建议：
阶段结论（PASS / BLOCKED / PARTIAL）：
```
P0-01 额外附当前模块映射、现有修复证据、旧测试兼容情况、实际 DB schema 与路径（不暴露个人绝对路径/数据）、当前 MCP/CLI 工具清单、真实联网状况。
交付给外部审查者：阶段报告、git diff --stat、相关 git diff（剔除隐私和 token）、失败日志及必要源码。不要每次复制完整仓库；不把测试通过当投资收益证据。


## 进度记录

- 2026-12-19：P0-01（当前工程基线盘点）已通过 ChatGPT 独立审查（判定通过）。独立测试在安装 `pypdf` 后 114 项全部通过；审查发现 `tests/test_skill_contract.py` 的 `test_frontmatter` 依赖仓库根目录名称，要求在软件包与 Skill 分离时修正为检查实际发布的 Skill 目录，而不是删除测试（已在 P0-02 修正）。基线报告：`docs/v4/status/P0-01.md`、`docs/v4/BASELINE-ACTUAL.md`。
- 2026-12-20：P0-02（独立可安装软件包、统一入口、配置管理和日志基础）完成开发，等待独立审查。交付：`pyproject.toml`、`src/vip/`（`vip` / `vip-mcp` 入口、旧 `scripts/` 兼容包装）、统一配置优先级、stderr 日志、doctor 隔离临时库与非零退出码、独立 Skill 目录 `skills/value-investing-pro/`、根 `CLAUDE.md`、测试更新与新增、安装/使用/开发文档更新。未修改财务模型、估值/决策规则，未迁移真实用户数据库，未 push。阶段报告：`docs/v4/status/P0-02.md`。

- 2026-12-20：P0-02 已通过 ChatGPT 独立审查（137 项测试全部通过无跳过、wheel 构建安装、目录外运行、29 工具、四情景 DCF/IRR/买入上限一致、doctor/demo 不污染正式数据目录）。审查发现 `vip build-case` 未传递完整配置解析后的数据库路径；已补修：标准研究模式使用统一配置路径、新增 `--offline` 纯离线模式、旧 `scripts/build_case.py` 保持无 `--db` 即离线的旧语义，并明确包/API/模型/MCP 协议/Schema 版本语义（MCP `serverInfo.version` 由硬编码 3.0.0 改为包版本并记录解释）。补修报告：`docs/v4/status/P0-02-fix.md`；测试日志：`docs/v4/status/P0-02-fix-test-log.txt`；P0-02 关闭。

- 2026-12-20：P0-02 补修完成并提交（commit `67f0505`）：`vip build-case` 使用统一解析后的数据库路径、新增 `--offline` 纯离线模式、旧 `scripts/build_case.py` 保持无 `--db` 即离线的旧语义；明确包/API/模型/MCP 协议/Schema 版本语义，MCP `serverInfo.version` 改为包版本并记录原硬编码 3.0.0 的解释。补修报告 `docs/v4/status/P0-02-fix.md`，测试日志 `docs/v4/status/P0-02-fix-test-log.txt`。P0-02 关闭。
- 2026-12-20：P0-03（数据库版本管理、备份恢复、迁移机制及工程测试规范）完成开发，等待独立审查。交付：`src/vip/schema.py`、`src/vip/database.py`、`Store` schema 校验（拒绝未知/未来、legacy 兼容、不自动迁移）、`vip db status|check|backup|migrate [--dry-run]|restore`、SQLite 在线备份+manifest、恢复校验与新路径限制、事务迁移/失败回滚/自动迁移前备份、`.gitignore` 强化、`scripts/run_tests.py`、`.github/workflows/ci.yml`、`docs/v4/DB-MIGRATION.md`、`ADR-007`、`docs/v4/status/P0-03.md` 与迁移/备份恢复演练证据。未修改财务模型/估值/决策规则，未触碰真实用户数据库，未 push。

- 2026-12-20：P0 补充加固（独立审查修复）完成：`database.py` 将结构/外键/完整性/记录哈希验证全部移至迁移事务 COMMIT 前（失败回滚）；`schema.py` 增加规范化 SQL DDL 对比（CHECK/UNIQUE/COLLATE/DEFERRABLE/ON CONFLICT）、`PRAGMA foreign_key_list` 外键校验、`PRAGMA index_xinfo` 索引字段/方向/排序规则校验、异常 schema 对象与 `sqliteX` 名称识别；`Store` 空库初始化显式事务并在提交前验证；新增故障注入回归测试（内容损坏、外键孤儿、结构异常、空库初始化/Store 初始化失败注入）。未改财务模型/决策规则，未触真实库，未 push。随后按用户授权连续进入 P1。
- 2026-12-20：P0 补充加固提交完成（commit `106865c`）：迁移/空库初始化逻辑验证均在事务提交前完成并失败回滚，schema 校验强化 DDL/外键/索引/异常对象识别，新增故障注入/原子性回归；随后按用户授权连续执行 P1。
- 2026-12-20：P1-01 完成并提交（commit `a7d0f3f`）：Eastmoney `push2his` 主源一次重试 + 固定 HTTPS 主机 Tencent 不复权 K 线披露回退；详细资产负债表映射 `shares`/`minority_equity`；doctor/collect_company 暴露回退降级；HTTP-200 解析失败不缓存、重试捕获断连、legacy 映射复验、可见缓存复用、跨源主源优先；独立子代理审查 10 项全部修复；三家非金融企业真实联网验收与接口调查证据记录于 `docs/v4/status/P1-01*`。
- 2026-12-20：P1-02 完成并提交（commit `532a414`）：归档复用/refresh（financials/prices/filings/profile/universe/download_filing）、缓存最新观测时间、`ArchiveIntegrityError` 不被回退掩盖、快照跨 raw 逻辑观测去重、冲突/provider 排序确定性、`snapshot_id` 覆盖修订历史、`superseded` 标记、filings 缓存标志；同发布日回填修订显式冲突并如实文档化限制；独立子代理审查 10 项全部修复；`tests/test_p1_data.py` 15 项与真实增量验收 `docs/v4/status/P1-02*`。
- 2026-12-20：P1-03 完成并提交（提交后哈希见 `git log -1`）：`data.metrics` 全期间并集、scope/unit 规范校验与异常、`evidence_meta`、严格 balance（1e-9 相对/1e-6 绝对）与 EPS（2% 相对、同 scope）容差、`CORE_METRICS` 增 shares/minority、四类业务异常测试；`suggest_primary_claims` 仅绑定归档 vendor fact、EPS 不自动匹配、扫描 minority_equity；`verify_claim` 校验 vendor_fact_id 绑定；独立子代理审查 9 项全部修复；`tests/test_p1_metrics.py` 12 项与三家真实验收/PDF vendor-backed 匹配 `docs/v4/status/P1-03*`（EPS/每股加权股数缺失保持 UNKNOWN；语义状态 UNKNOWN）。
- 2026-12-20：P1 统一阶段报告（`docs/v4/status/P1-STAGE-REPORT.md`）、实际测试日志（`P1-test-log-system-no-pypdf.txt`、`P1-test-log-venv-pypdf.txt`）与 Git 变更摘要已生成并提交；dev 源码 ZIP（`value-investing-pro-dev-p1.zip`）由最终提交 HEAD 生成（见最终交付说明）。系统 Python（无 pypdf）214 项 OK 且 1 项可选 skip，venv pypdf 7.4.2 214 项全部通过；P1 阶段结束并暂停，不进入 P2，等待审查/下一步指示。
- 2026-12-20：P1 补修完成开发、独立子代理审查（16 项问题全部修复）与提交：CLI/MCP 显式 `refresh`/`offline` 模式及共享缓存/旧报告名兼容；Schema v2（迁移 `1->2`/`0->1->2`）区分首次/最近获取时间与质量标记、持久化正式快照/精确事实 ID/run 绑定并保证旧研究/review 不受同发布日修订影响，旧 v0/v1 研究兼容且不自动迁移；毛利率/净利率/基年语义会计口径与跨科目 flow basis 检查；详细东方财富报表映射补充 P2 字段（`eastmoney-map-3`/`vip-metrics-2`）并修复期末现金映射，缺失字段列入 `missing_p2` 保持 UNKNOWN。报告：`docs/v4/status/P1-CORRECTIONS.md`；真实小样本：`P1-corrections-live-check.json`；测试 237 项通过（系统 1 项可选 PDF skip）。随后进入 P2-01。
- 2026-12-20：P2-01 完成并提交：固化 `tests/fixtures/v2_regression/`（CATL V2.0 DCF、V2.1 synthetic case/legacy 输出、P2 前 engine baseline）与 `tests/test_p2_01_regression.py`（旧数学复现 + F-01..F-08 共 9 项已知缺陷 expectedFailure）；历史资料不进入实时库。报告：`docs/v4/status/P2-01.md`；全量 249 项（1 skip、9 expected failures）通过。
- 2026-12-20：P2-02 完成并提交：F-01 非经营收益拆分（现金利息/分红冲减投资账面/权益法/FV/处置收益与对价、显式现金税、投资账面毛额滚动）、F-02 动态经营现金与受限现金（FCFF 扣除 Δop/Δres、终值储备增长扣除、minimum_cash 总现金口径）、F-05 版本化 NWC 分类映射/组件投影/负 NWC 反转警示/组件与分类敏感性；独立重建与 audit 路径同步强化；独立审查 12 项全部修复；报告 `docs/v4/status/P2-02.md`；全量 273 项（5 expected failures 留待 P2-03）通过。

- 2026-12-20：P2-03 完成并提交（`git log -1`）：F-03 互斥退出估值（`valuation-policy-1`：`parent_eps_pe` 不重复加桥 / `operating_ev_bridge` 期末桥接一次）；F-04 动态回购（`buyback-policy-1`：回购上限受可用现金及 `max(minimum_cash, op+res)` 现金下限约束、固定/上期EPS-PE 价格路径、加权/期末股数与累计注销/库存股）；F-06 终值收敛诊断与再投资护栏；F-07 `financing-policy-1` 约束、压力情景逐年不优于基准（增长率/毛利率/税率/利率/capex/DA/payout/buyback/debt_change/非经营/WC）、场景融资政策约束与 `stress_diagnostics`；F-08 时点/桥接归属；`minimum_cash` 非负校验；独立 Decimal 重建与 `audit_model` 键集合/容差/说明文本一致化；`build_case` 政策/情景融资/provenance/压力不变量；legacy 入口拒绝新政策。独立子代理审查 13 项全部修复；报告 `docs/v4/status/P2-03.md`；全量 313 项（1 项可选 PDF skip）通过。随后进入 P2-04。