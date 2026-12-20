# V4 P3 阶段交付报告（P3-01 + P3-02）

日期：2026-12-20。阶段范围：持久化研究工作流（P3-01）与自动报告/审查/薄 Skill（P3-02）。Git 提交：P3-01 `22bb441`；P3-02 见 `git log -1`。未进入 P4，未 push。

## 1. 目标与完成范围

| 任务 | 交付 | 状态 |
|---|---|---|
| P3-01 | 研究状态机、冻结快照、内容寻址产物、幂等、断点恢复、上下游失效、Schema v3 迁移、CLI/MCP 工作流服务 | 完成；独立审查 12 项全部修复；`docs/v4/status/P3-01.md` |
| P3-02 | 程序生成关键数字/单位/表格/报告 manifest 与篡改检测、结构化 AI 假设交接、独立反方审查/回应/复审、价值投资框架问题（不机械评分）、CLI/MCP 共享服务、薄 Skill、单指令研究、人工确认暂停/恢复、三家企业真实端到端验证 | 完成；独立审查结论与修复见 `docs/v4/status/P3-02.md` |

### P3-01 关键实现
- Schema v3：`workflows`（唯一幂等键、请求摘要、body digest）、`workflow_stages`（追加式尝试、状态/attempt/input_digest/输入输出 artifact IDs/日志/error/起止时间/行 digest）、`artifacts`（内容寻址）。通过既有迁移框架提供 `0→1→2→3`、`1→2→3`、`2→3` 与空白库初始化；legacy v0/v1/v2 保持可读/可研究/不自动迁移；迁移事务化、先验证备份、失败回滚；`vip db check` 校验新表行哈希与结构。
- 13 阶段固定状态机：`collect→normalize→snapshot→historical_metrics→NEEDS_AI→forecast→valuation→mathematical_audit→NEEDS_REVIEW→opportunity_risk→decision→report→archive`；每阶段记录输入/输出 artifact IDs、input_digest、状态、尝试次数、日志与错误。
- 冻结快照：snapshot 阶段持久化正式快照 artifact；后续推进/审核/报告均绑定该 `snapshot_id`，后续归档修订不改变旧研究。`pipeline.evaluate`、`build_case.build`、`pipeline.register_review`（含 CLI `--snapshot-id`）、`prepare_evidence` 支持快照绑定。
- 失效与幂等：显式全上游依赖 + 请求切片 + 版本/环境/模型标识 + 外部审核摘要进入 input_digest；上游/输入/审核变化使下游 `INVALIDATED`/工作流 `STALE`，resume 重新计算并保留旧 attempt/artifact；相同幂等键相同请求重放 `idempotent_replay=true` 且不重复逻辑产物；同 key 改 symbol/cutoff 拒绝；无变化暂停 stage 重复 resume 不新增 attempt。
- 恢复与完整性：中断/失败记录可恢复；阶段完成到 workflow 指针保存之间崩溃通过 `_reconcile_pointers` 恢复；阶段行 digest、workflow body digest、artifact 哈希/内容 ID、冻结快照持久化重载与跨阶段绑定均在 `status`/`verify_workflow`/`db check` 中校验；`SKIPPED` 仅允许显式 allow_unreviewed 的 NEEDS_REVIEW 且有说明，不能替代必需门槛。
- 人工审核分离：NEEDS_REVIEW 无有效独立本地人工审核时暂停；AI handoff 不能写入 gate/human 审核字段、确认风险政策或 verified alternatives；缺 falsification/provenance 的结构化 handoff 被拒绝；allow_unreviewed 显式记录但 gates 保持 UNKNOWN、决策 DEFER。

### P3-02 关键实现
- 程序报告（`src/vip/v3/report.py`）：从冻结 evaluation artifact 程序生成 233 个字段（历史实际/UNKNOWN、估值/退出/IRR/终值占比、价值区间、压力/综合压力、敏感性、gates、决策、元数据）及表格、Markdown 与 manifest；字段含 ID/值/单位/格式/展示状态/来源路径；manifest 绑定源结果哈希、字段/表格哈希、报告产物 ID 与人工/反方审查摘要；验证重算字段/表格、重渲染 Markdown 并核对哈希与绑定，篡改数字/单位/字段 ID/表格/文本/manifest/源结果均被检出。
- AI 定性叙事只允许 `{{field:<id>}}` 程序插值；复制关键金额、未知字段 ID、gate/human 状态键、score 键被拒绝；自由数字显式 `freeform_numbers_verified=false`（保留抽查），不虚假声称全量验证。
- 价值投资框架问题：能力圈、护城河、资本配置/管理层、财务安全/生存风险、估值/安全边际、反方/证伪/机会成本映射研究问题、证据字段/来源与确定性 gates，合并结构化 handoff 的 research_questions；`scoring=NO_MECHANICAL_SCORE`。
- 独立反方 AI 审查（`src/vip/v3/adversarial.py`）：绑定 case/bundle/result hashes；finding 含 finding_id/severity/claim/evidence/建议修复；主研究者 response 不关闭 finding；复审必须 supersedes 前轮并对全部前轮 finding 给出 resolution + rationale；case/result 变化自动 stale；旧 hash 复审被拒绝；禁止伪造人工/风险 gate，始终 `identity_authenticated=false` 与限制说明；人工 review 仍仅本地 CLI。
- 共享服务：工具注册表共 42 项（新增 workflow 7 项 + P3-02 6 项）；CLI `vip workflow ...`/`vip research ...`（含 report/verify-report）与 MCP 工具共享同一函数；`vip research start request.json` 为单指令入口；薄 Skill 精简为操作流程并链接 workflow-and-report 文档。

### 三家企业真实端到端验证（临时 Schema v3 库，真实联网）
- 证据：`docs/v4/status/P3-live-validation.json`（`live_requests:true`、`mock_data:false`、脱敏）与 `docs/v4/status/P3-CATL-end-to-end-report.md`。
- 时间/数据：cutoff `2026-12-18`，actual_period `2025-12-31`，2026 年基准为显式 illustrative bridge；workflow collect 阶段实际请求三表/公告索引/近期行情；东财行情失败按披露回退 Tencent（`recent_prices=DEGRADED` 记录于 collect artifact/JSON）。
- 三家均：初始暂停 NEEDS_AI → 提交结构化 assumptions（21 变量完整 provenance、falsification、research_questions、narrative）→ 完成 13 阶段 → 冻结快照、双审计、报告生成、verify_workflow、verify_workflow_report（233 字段）全部 PASS；独立反方 AI 审查完成两轮（第一轮 2 findings，主研究者回应不关闭，叙事修订，第二轮全部 RESOLVED 且无新 finding；身份未认证/stale=false）；`database.check` PASS（schema 3）；source/economic=UNKNOWN、decision=DEFER、缺失 `eps_basis_shares` 保持 UNKNOWN，人工审核未伪造。
  | 公司 | base 每股价值（illustrative） | 2026-12-18 收盘 | 决策 |
  |---|---|---|---|
  | 300750.SZ 宁德时代 | 392.4273 CNY/share | 205.3 CNY/share | DEFER |
  | 600519.SH 贵州茅台 | 1287.3984 CNY/share | 1516.44 CNY/share | DEFER |
  | 000333.SZ 美的集团 | 93.7103 CNY/share | 93.3 CNY/share | DEFER |

## 2. 独立审查与修复

- P3-01：独立子代理 12 项（1 BLOCKER、5 MAJOR、6 MINOR）全部修复：隐藏快照依赖失效、阶段完成/指针保存非原子崩溃恢复、人工审核冻结快照绑定、阶段行/快照篡改检测与 verify integrity、预检查异常不遗留 RUNNING、版本/环境/模型标识记录与版本变更失效、暂停重复 resume 去重、结构化 assumptions 最低字段强制、malformed stage 行稳健检查、外部审核变化失效、请求键白名单/归档 request_digest、CLI/MCP 细节；详见 `docs/v4/status/P3-01.md`。
- P3-02：独立子代理审查 6 项（3 MAJOR、3 MINOR）全部修复：报告校验完全重算程序字段/tables_by_id/框架/证伪/关键证据/元数据并绑定 workflow 外部输入；反方审查绑定 evaluation/decision 哈希并识别下游失败/人工审核导致失效；综合压力/敏感性金额复制拒绝；完整 case 标记 legacy/non-canonical 并明确 canonical assumptions 强制契约；research_questions evidence_ids 来源校验；live 证据以当前代码重跑并嵌入 findings/response/复审状态与 runtime。详见 `docs/v4/status/P3-02.md` 第 2 节。

## 3. 测试与证据

- 系统 Python（无 pypdf）与隔离 venv（pypdf 7.4.2）实际运行日志：`docs/v4/status/P3-test-log-system-no-pypdf.txt`、`P3-test-log-venv-pypdf.txt`（系统 379 项 OK，1 项可选 PDF skip；venv 379 项 OK，无跳过）。
- P3-01 专项测试 `tests/test_p3_01_workflow.py`；P3-02 专项测试 `tests/test_p3_02_report_review.py`；新增/更新测试覆盖状态机恢复/失效/幂等/篡改/版本/审核绑定，报告字段/单位/表格/manifest/篡改/占位符，AI handoff 与禁止伪造，反方审查/回应/复审/失效，CLI/MCP 同服务。
- 联网验证证据已脱敏；临时数据库运行，未触碰默认用户数据库（保持 663552 bytes / 2026-12-19 21:59:09 +0800）；未删除测试提高通过率。

## 4. Git 变更摘要

- 已有提交：P2 补修 `4c42d0b`；P3-01 `22bb441`（Schema v3、workflow 状态机/恢复/失效/校验、CLI/MCP 工作流服务、P3-01 报告及回归测试）。
- P3-02 提交（见 `git log -1`，提交信息 `feat(v4): P3-02 program report, adversarial review, shared services and thin Skill`）：
  - 核心：`src/vip/v3/report.py`（程序字段/单位/表格/Markdown/manifest 与全量重算篡改校验）、`src/vip/v3/adversarial.py`（反方审查/回应/复审/哈希失效）、`src/vip/v3/workflow.py`（报告/人工审核/反方审查集成与依赖绑定）。
  - 测试：`tests/test_p3_02_report_review.py`（新增 7 项）、`tests/test_p3_01_workflow.py`（补充回归）；全量 379 项。
  - Skill/文档：`skills/value-investing-pro/SKILL.md`（薄 Skill）、`references/workflow-and-report.md`、`README.md`、`CHANGELOG.md`、`docs/v4/09-STATUS-AND-ADR.md`。
  - 阶段证据：`docs/v4/status/P3-02.md`、`P3-STAGE-REPORT.md`、`P3-live-validation.json`、`P3-CATL-end-to-end-report.md`、`P3-test-log-system-no-pypdf.txt`、`P3-test-log-venv-pypdf.txt`。
- 阶段全部变更见 `git diff 4c42d0b..HEAD --stat`；无数据库、密钥、本地持仓或私人研究进入 Git。

## 5. 已知限制与安全确认

- 报告验证的是程序字段/表格/占位符与冻结结果和 manifest 的一致性，不认证来源真实、会计语义或经济假设；自由自然语言数字保留抽查；不构成投资建议或收益保证。
- 本地平台不能认证人工或反方 AI 审查身份；独立反方 AI 审查永远不等于人工审核，人工 review 仍由独立本地 CLI 登记。
- 状态机不驻留后台；暂停需显式 resume；工作流输出是条件研究产物，不是自动交易指令。
- live 验证使用 illustrative 假设与 2026e 显式 bridge，缺失字段保持 UNKNOWN、决策 DEFER；不构成真实估值结论或收益证据。
- 安全确认：未修改/读取默认用户数据库；未自动交易；未绕过访问限制；未引入未授权付费服务；未提交密钥/持仓/数据库/私人研究；未 push/reset/force push；未进入 P4。
