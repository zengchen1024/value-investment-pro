# 进度、设计决策及阶段报告

## 当前状态
- 计划版本：V4.0 工程设计基线。
- 目标仓库：value-investment-pro / dev。
- 当前 HEAD：`dev` 分支 P0-03 完成提交（P0-02 起始 HEAD `a25d281`，P0-02 补修提交 `67f0505`；具体哈希以 `git log -1` 为准）。
- 当前任务：P0 补修（迁移提交前完整性验证、schema 外键/索引/异常对象强化、空库初始化原子性与故障注入测试）已完成；P1-01/P1-02/P1-03 实施中（用户已授权连续执行整个 P1）。P0-03 已完成开发并提交，待独立审查；P0-02 已通过独立审查并补修关闭。
- 已有实现：V3.0.0 核心业务模块已迁入可安装包 `src/vip/`（提供 `vip` 与 `vip-mcp`）；`scripts/` 保留为兼容包装；Skill 已独立到 `skills/value-investing-pro/`；配置优先级、stderr 日志、doctor 临时库/退出码基线已完成；`vip build-case` 配置传递与 `--offline` 语义已补修；版本语义（包 4.0.0.dev0 / API 3.0.0 / 模型 2.1.0 / MCP 协议会话协商 / Schema 当前 1、legacy 0）已明确；P0-03 新增 `src/vip/schema.py`、`src/vip/database.py`、`vip db status|check|backup|migrate|restore`、事务化迁移与自动验证备份、未知/未来 schema 拒绝、只读检查、离线测试入口与 CI 工作流。实际盘点见 `docs/v4/BASELINE-ACTUAL.md`，P0-01 已通过独立审查。
- 当前阻塞：P0-03 无阻塞。真实数据源方面 `eastmoney_price` 在 P0-02 实测仍失败（留给 P1-01）；Tushare 无 token 未验证；`10-BASELINE.md` 所述 V2.1 历史 ZIP 不在当前仓库；本地环境只有 Python 3.14.4，声明最低 3.10 未在本地执行（CI 已配置 3.10/3.14）；默认路径既有 SQLite 文件未触碰，去留待负责人决定。
- 用户待批准：P1-01 及后续阶段、默认路径历史冒烟 SQLite 文件的保留/清理、重大方法论/数据破坏/风险政策变更。

## 初始设计决策（建议随文档提交确认）
| ADR | 决策 | 理由/代价 |
|---|---|---|
| ADR-001 | 模块化单体，Skill 与核心包分离 | 低维护成本；暂不微服务 |
| ADR-002 | SQLite 本地优先、原始数据不可覆盖、快照版本化 | 可复用及追溯；需要迁移和备份 |
| ADR-003 | CLI/MCP 复用服务 | 多 Agent 兼容；需维护契约 |
| ADR-004 | 预测区间与证伪优先 | 防虚假精确；不提供保证 |
| ADR-005 | 数据、数学、经济审核及用户授权分离 | 关键不明时拒绝正式动作；可能更频繁 DEFER |
| ADR-006 | 先数据可靠再扩模型、再回测 | 控制变量；阶段性延迟新功能 |
| ADR-007 | SQLite Schema 版本化（当前 1、legacy 0）、显式事务化迁移、SQLite 在线备份+manifest、恢复不覆盖、`vip db` 不暴露 MCP | 数据安全与可回滚；legacy 需显式迁移；详见 `docs/v4/ADR-007-DATABASE-LIFECYCLE.md` |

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
