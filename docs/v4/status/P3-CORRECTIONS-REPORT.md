# V4 P3 遗留问题补修报告

日期：2026-12-20。范围：仅修复负责人列出的 4 项 P3 遗留问题；暂停 P4/P5，不扩大功能范围，不修改财务模型/估值/投资决策规则公式，不自动交易，不执行非演示性企业深度研究。最终文档/交付提交见 `git log -1`；未 push。

## 1. 完成范围与提交

| 项目 | 修复内容 | Git 提交 |
|---|---|---|
| 1. 反方审查有效性及未解决重大 finding 纳入积极行动认证门禁 | 缺失审查→UNKNOWN；过期/无效或存在未解决 CRITICAL/MAJOR finding→FAIL；当前有效且无未解决重大/关键 finding→PASS（仍披露 open minor/info 与 `identity_authenticated=false`）。`engine.decide` 始终要求 `adversarial_review` 与 `positive_action_certification` 门，缺失即注入 UNKNOWN；`BUY_REVIEW` 仅在所有基础门 + 风险政策空间 + 两项新门全 PASS 时可能产生。评估绑定哈希纳入人工审核内容、备选 run IDs 与 alternatives，审查自提交不让自己过期；人工审核内容变化使旧反方审查/决策失效。工作流决策/报告在反方提交后重新 finalize；状态对过期决策摘要做屏蔽并披露。 | `5abd7bb` |
| 2. 区分普通研究、深度研究与正式行动审核 | 显式 `research_mode`：`ordinary_research`（别名 `ordinary`）单次条件研究，自动跳过 `NEEDS_REVIEW` 并披露不认证积极行动；`deep_research`（`deep`）要求当前有效反方审查，暂停 `NEEDS_ADVERSARIAL_REVIEW`，提交有效审查后自动恢复，不声称人工审核；`formal_action_review`（`formal`）拒绝 `allow_unreviewed:true`，必须独立本地 `register-review` + 当前有效反方审查 + 全部确定性门槛才可能 `BUY_REVIEW`/`positive_action_certified=true`。省略模式保持旧兼容行为；`awaiting`、模式切换失效、状态屏蔽和提交后自动恢复均实现并测试，不伪造人工审批。 | `fd5c44f` |
| 3. 改善中文报告、金额单位、百分比及合理显示精度 | 报告 Markdown/表格/状态标签改为中文；显示金额为亿元、股数为亿股、每股为元/股、比率/百分比为 `%` 且保留两位小数；内部 `value`、规范 `unit` 与模型计算精度不变。字段/manifest 新增 `display_unit`，`verify_report` 仍从冻结结果重算全部字段/值/单位/展示/表格/Markdown 并严格校验，加入 `display_unit`/展示/旧 schema 篡改检测。报告数据/manifest schema 升至 `vip-report-data-2`/`vip-report-manifest-2`，工作流报告策略升至 `vip-report-2`，旧报告阶段失效并在恢复时重生成。AI 叙事占位符使用中文本地化展示；复制关键金额（含中文单位、去千分位、尾零、负数绝对值及百分比变体）被拒绝。 | `880f0a3` |
| 4. 同一 workflow 并发 start/resume 安全 | 增加简单非阻塞的按数据库独占 sidecar 锁 `<db>.workflow.lock`（POSIX `flock` / Windows `msvcrt` + 进程内 guard），覆盖 `start`、`resume`、`submit_assumptions`、`update_request` 与反方审查 `submit_review`/`submit_response`（含自动恢复期间持有外层锁）。并发调用立即以明确 `WorkflowBusyError`（in progress）拒绝，不进入写操作；异常/校验错误/成功后释放；锁文件保留避免删除竞态。Store 打开时固化绝对解析路径；修复空白库并发初始化竞态（`BEGIN IMMEDIATE` 后重新分类）；陈旧只读 POSIX 锁文件回退 `O_RDONLY` 加锁；无 OS 锁后端时 fail-closed 明确报错。 | `7446f73` |

同步更新：`skills/value-investing-pro/SKILL.md`、`references/workflow-and-report.md`、`agents/openai.yaml`、`README.md`、`QUICKSTART_CN.md`、`docs/v4/DB-MIGRATION.md`、`docs/v4/ADR-007-DATABASE-LIFECYCLE.md`、`src/vip/v3/tools.py` 工具说明（Schema 当前 v3、legacy 0/1/2、42 工具、研究模式、反方门禁、中文报告、并发锁），以及 WorkBuddy 本地安装说明/MCP 配置示例；最终文档/交付提交见 `git log -1`。

## 2. 独立子代理审查与修复

每一项均由独立只读子代理审查，发现的问题在提交前全部修复并补充回归测试：

- **项目 1（提交 `5abd7bb` 前）**：1 BLOCKER（`research_mode` 未进入请求白名单，正式模式路径不可用）、1 MAJOR（评估绑定遗漏人工审核内容与 alternatives，改人工审核不会使旧反方审查过期）、1 MINOR（`engine.decide` 对缺失新门未强制注入并阻断 BUY）。全部修复。
- **项目 2（提交 `fd5c44f` 前）**：1 MAJOR（`update_request(run=False)` 后旧决策仍暴露 `BUY_REVIEW`/`positive_action_certified=true`）、3 MINOR（暂停在 NEEDS_REVIEW 且评估/决策绑定为空时仍接受反方审查；`awaiting` 在失败/暂停/复用路径未正确清理或设置；Skill/reference 文档未同步）。全部修复。
- **项目 3（提交 `880f0a3` 前）**：无 BLOCKER；3 MAJOR（负零百分比显示为 `-0.00%`；显示值数字变体如 `4,237 亿元`/`116.1 元/股`/`2.00%` 可绕过复制拒绝；报告格式改变未升 schema/策略版本导致旧报告校验失败却不会失效重生成）、2 MINOR（状态/占位符中文本地化不完整；新测试类放在 `if __name__ == '__main__'` 之后直接执行被漏跑）。全部修复，并拆分独立测试文件、补充负零/复制变体/旧 schema/状态本地化/占位符测试。
- **项目 4（提交 `7446f73` 前）**：无 BLOCKER；1 MAJOR（相对路径 Store 在 cwd 改变后锁文件路径与 SQLite 实际文件不一致）、5 MINOR（空白数据库并发首次初始化报“table already exists”而非安全完成；陈旧只读锁文件导致原始 `PermissionError`；无 OS 锁后端时静默 fail-open；新测试类位于 `__main__` 之后；线程/子进程测试失败路径缺 finally 释放与超时读）。全部修复，并补充相对/绝对路径锁一致、并发空白库初始化、只读锁文件、fail-closed 后端、测试超时清理回归。

## 3. 测试与证据

- 全量离线回归（仅临时数据库，无实时网络调用、无企业深度研究重跑）：
  - 系统 Python 3.14.4（无 pypdf）：`docs/v4/status/P3-corrections-test-log-system-no-pypdf.txt`，`Ran 400 tests ... OK (skipped=1)`，退出码 0；跳过项为可选 PDF 依赖测试。
  - 隔离 venv（pypdf 7.4.2）：`docs/v4/status/P3-corrections-test-log-venv-pypdf.txt`，`Ran 400 tests ... OK`（无跳过），退出码 0。
- 专项回归文件：
  - `tests/test_p3_corrections.py`（项目 1/2 门禁、绑定、模式、awaiting 语义；12 项）。
  - `tests/test_p3_report_formatting.py`（中文显示单位/百分比/精度、内部值保持、`display_unit` 严格 manifest、显示舍入边界与复制变体拒绝；2 项，2026-12-20 拆分自补修测试）。
  - `tests/test_p3_concurrency.py`（独占锁 start/resume/review 拒绝与释放、线程并发、跨进程、相对路径 cwd 变化、只读锁文件、无后端 fail-closed、并发空白库初始化、超时清理；7 项）。
  - `tests/test_p3_02_report_review.py`（报告字段/表格/manifest/篡改/占位符/工作流集成；7 项，已更新中文展示断言但未降低校验标准）。
- 默认真实用户数据库未触碰：`/home/cz/.value-investing-pro/research.sqlite3` 在本次补修前后保持 `663552 bytes`、mtime `2026-12-19 21:59:09.899822353 +0800`。未删除测试提高通过率。

## 4. WorkBuddy 交付物与本地安装

- 简明安装说明：`docs/WorkBuddy-INSTALL.md`（Python 3.10+ 安装、Schema v3 旧库升级提示、WorkBuddy Skill 导入方式、本地 MCP 配置、Windows `python -m vip.mcp_server` 替代示例、验证步骤、研究模式与安全约束）。
- 本地 MCP 配置示例：`examples/workbuddy_mcp_config.json`（`vip-mcp`，无密钥/个人信息/绝对用户路径；其它平台替代命令见安装说明）。
- 可单独导入 WorkBuddy 的 Skill ZIP：`value-investing-pro-workbuddy-skill.zip`（压缩包根目录直接包含 `SKILL.md`、`references/`、`agents/openai.yaml`，无数据库/密钥/缓存）。
- 完整 dev 源码 ZIP：`value-investing-pro-dev-p3-corrections.zip`（由最终提交 HEAD 使用 `git archive` 生成，包含全部源码、测试、Skill、文档、说明与测试日志，不含忽略的本地数据库/密钥/ZIP 自身/私人研究）。

## 5. 安全确认、限制与停止状态

- 未进入 P4/P5；未 push、未 force push、未 reset；未修改默认用户数据库；未访问未授权付费数据源或绕过访问限制；未自动交易；未提交密钥、持仓、数据库或私人研究。
- 未修改财务模型/估值/决策规则公式；仅按任务增加门禁、模式、显示层与并发保护。内部计算与 manifest 重算校验标准未降低。
- 历史真实联网 P3 证据 `docs/v4/status/P3-live-validation.json` 与 `docs/v4/status/P3-CATL-end-to-end-report.md` 为 P3-02 阶段产物（`vip-report-1`/英文展示格式），按要求未重新执行企业深度研究；历史报告顶部已加说明，规范值与门槛未变。旧格式报告与 `vip-report-data-1`/`vip-report-manifest-1` 不在严格校验中静默通过，恢复工作流时会重新生成当前格式。
- 并发保护为按数据库粗粒度写操作独占锁（简单明确拒绝而非排队/细粒度锁）；POSIX 跨进程/线程行为已实际测试，Windows `msvcrt` 分支已实现但本机 Linux 环境未实际执行；WorkBuddy 宿主级 Skill 导入与 MCP 界面兼容性需在用户本机 WorkBuddy 版本复核（安装说明已注明备用 CLI 路径）。
- 中文报告显示为两位小数展示舍入，不改变内部精度；程序警告与决策原因保留技术英文标识；显示舍入不是来源真实性、会计语义或投资回报保证。
