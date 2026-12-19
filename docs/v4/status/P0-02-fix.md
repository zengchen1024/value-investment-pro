# 阶段报告：P0-02 补修（build-case 配置传递与版本语义）

日期：2026-12-20

分支 / 起始HEAD / 结束HEAD：`dev` / `5b98139`（P0-02 主体提交）/ 本次 P0-02 补修提交（提交后以 `git log -1` 为准）

目标与实际完成范围：独立审查确认 P0-02 主体通过（137 项测试全部通过、Wheel 安装、目录外运行、29 工具、四种合成情景 DCF/IRR/买入上限与迁移前一致、doctor/demo 不污染正式数据目录），但发现 `vip build-case` 未把配置解析后的数据库路径传给 `build_from_files`。本补修修复该配置缺陷、保留旧 `scripts/build_case.py` 调用语义、增加明确 `--offline` 纯离线构建、明确五类版本语义并更新 Skill/CLI/README 说明与回归测试。未修改财务模型、估值/决策规则；未触碰真实数据库；未 push。阶段结论 **PASS**（待独立审查关闭 P0-02）。

## 已完成需求（对应 P0-02 补修要求与证据）

| 补修要求 | 完成情况 | 证据 |
|---|---|---|
| 修复 build-case 配置传递：标准研究模式使用统一配置解析结果 | 完成 | `src/vip/cli.py` build-case 分支现使用 `cfg.db_path`（由 `resolve_config` 按 CLI > 环境变量 > 配置文件 > 默认值解析），不再直接使用 `args.build_db/args.db`；`--config` 指定 `db_path` 可正确传入 `build_from_files` 并绑定归档证据/价格 |
| 保持 CLI > 环境变量 > 配置文件 > 默认值优先级 | 完成 | `test_build_case_cli_uses_resolved_config_database`（`--config`、`VIP_CONFIG`）；`test_build_case_cli_config_precedence`（`VIP_DB` 覆盖配置文件、显式 `--db` 覆盖环境/配置）；原有 `tests/test_config.py` 全通过 |
| 保留明确纯离线 Case 构建能力，增加 `--offline` | 完成 | `vip build-case ... --offline` 不打开任何数据库、忽略数据库配置；输出 `bundle: null`；`--offline` 与 `--db` 同时使用明确报错（退出码 2）；`test_build_case_cli_offline_ignores_database_config` 验证配置库哈希不变、环境指定的缺失库未被创建 |
| 明确兼容旧 `scripts/build_case.py` 行为，不静默改变旧调用语义 | 完成 | `scripts/build_case.py` 改为调度 `python -m vip.build_case`（保持其原行为：不传 `--db` 即离线、不读取 `VIP_DB`/配置文件/默认库）；`tests/test_build_case.py::test_legacy_wrapper_build_case_preserves_offline_default` 验证在配置/环境均指向数据库时，旧包装不传 `--db` 仍输出 `bundle: null`，传 `--db` 才绑定归档；`vip build-case` 与旧包装传 `--db` 时结果一致（原 parity 测试保留） |
| 新增端到端测试，覆盖各配置来源及离线模式 | 完成 | `tests/test_build_case.py` 新增 4 项端到端测试（共 10 项）；`tests/test_versions.py` 新增 4 项版本语义测试；总测试数 145 |
| 更新 Skill 及 CLI 使用说明 | 完成 | `skills/value-investing-pro/SKILL.md`、`references/v3-case-and-review.md`、`README.md`、`QUICKSTART_CN.md`、`CHANGELOG.md` 更新 `vip build-case [--db | --offline]`、旧包装语义及版本语义说明；CLI `--help` 含 `--offline` 说明 |
| 明确版本语义并检查 MCP 仍报告 3.0.0 的解释 | 完成 | 见下节“版本语义”；`vip/__init__.py` 统一常量；MCP `serverInfo.version` 由硬编码 `3.0.0` 改为 `PACKAGE_VERSION`；`tests/test_versions.py` 覆盖 |

## 版本语义（明确区分，不强制一致）

| 版本标识 | 当前值 | 含义、来源与兼容说明 |
|---|---|---|
| 软件包版本 `vip.__version__` / `PACKAGE_VERSION` | `4.0.0.dev0`（与 `pyproject.toml` 同步） | 安装的软件包版本；`vip doctor` 的 `package_version`；MCP `serverInfo.version` |
| API 版本 `API_VERSION` | `3.0.0` | 研究结果/工具响应契约版本；保留为运行结果、doctor 与错误载荷的 `version` 字段，以兼容已保存 V3 run 与现有测试；本次未变 |
| 财务模型版本 `MODEL_VERSION` | `2.1.0` | 保留的 V2.1 统一四情景预测/估值模型契约（`legacy_run` 返回 `version`、doctor `model_version`）；本次未改模型 |
| MCP 协议版本 | 握手协商，支持 `2024-11-05`、`2025-03-26`、`2025-06-18`、`2025-11-25` | `MCP_PROTOCOL_VERSIONS`；`initialize` 的 `protocolVersion` 协商结果，与软件包版本无关；不支持的新版本回退到最后一个支持版本 |
| 数据库 Schema 版本 | 当前代码基线尚未写入版本（`PRAGMA user_version=0`）；P0-03 引入 `CURRENT_SCHEMA_VERSION=1` 与 `0→1` 迁移 | `PRAGMA user_version` 表示；P0-03 实现旧库识别/迁移/备份；本补修不改数据库结构 |

**关于 MCP 服务仍报告 `3.0.0` 的结论**：检查 `src/vip/mcp_server.py` 历史可见该值在 V3.0 初版中与 `API_VERSION` 一起硬编码为 `'3.0.0'`，P0-02 迁移时原样保留，并非经过设计的协议兼容契约（MCP 协议级别由 `protocolVersion` 单独协商）。因此判定为**迁移时未更新的实现版本**，本次改为报告 `PACKAGE_VERSION`（`4.0.0.dev0`），与研究结果 `version`（`API_VERSION=3.0.0`）及 MCP 协议版本明确分离；升级后 `protocolVersion` 协商与工具行为不变。记录于本报告与 README “Version semantics” 节，无需 ADR（不改变投资方法、数据或工具接口契约）。

## 未完成/阻塞

- 本补修范围无未完成项、无阻塞。
- 非本补修范围：`eastmoney_price` 真实端点失败留给 P1-01；`pypdf` 为可选依赖（无 pypdf 时 PDF 测试显式 skipped）；V2.1 历史 ZIP 不在仓库；默认路径既有冒烟 SQLite 未触碰。均按 P0-01/P0-02 记录继续留待后续阶段。
- 未 push。

## 变更摘要（文件、原因）

- `src/vip/cli.py`：`build-case` 子命令增加 `--offline`；标准模式传入 `cfg.db_path`；`--offline` 与 `--db` 冲突报错；保持统一配置解析顺序。
- `src/vip/build_case.py`：`build_from_files(..., db_path=None)` 保持；模块 `main`（旧包装调用）增加互斥 `--offline`，保持“无 `--db` 即离线”的旧行为；文档字符串更新。
- `scripts/build_case.py`：兼容包装改调度 `python -m vip.build_case`，保留旧 `build_case.py` 语义（不再走会默认使用配置库的 `vip.cli build-case`）。
- `src/vip/__init__.py`：新增/集中 `PACKAGE_VERSION`、`MODEL_VERSION`、`MCP_PROTOCOL_VERSIONS`，`__version__` 与 `PACKAGE_VERSION` 同值；保留 `API_VERSION='3.0.0'`。
- `src/vip/mcp_server.py`：`SUPPORTED = MCP_PROTOCOL_VERSIONS`，`serverInfo.version = PACKAGE_VERSION`；docstring 解释版本语义。
- `src/vip/doctor.py`：增加 `model_version` 字段（保留 `version`/`package_version`）。
- `src/vip/v3/pipeline.py`、`src/vip/legacy_run.py`：`version` 字段改用 `API_VERSION`/`MODEL_VERSION`（值不变）。
- `tests/test_build_case.py`：新增 4 项端到端测试；`tests/test_versions.py`：新增 4 项版本语义测试。
- 文档：`README.md`（build-case 用法 + Version semantics 表）、`QUICKSTART_CN.md`、`skills/value-investing-pro/SKILL.md`、`skills/value-investing-pro/references/v3-case-and-review.md`、`CHANGELOG.md`、`docs/v4/09-STATUS-AND-ADR.md`、本报告与脱敏测试日志 `docs/v4/status/P0-02-fix-test-log.txt`。

## 实际测试（命令、退出码、数量、失败、日志位置）

- 环境：Python 3.14.4，系统默认无 `pypdf`。
- 命令：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`
- 退出码：`0`；结果：**Ran 145 tests，144 passed，1 skipped，0 failures/errors**；跳过项 `test_v3_adapters.AdapterTests.test_pdf_parser_real_blank`（`optional pypdf not installed`）；无 `SyntaxWarning`。
- 日志：`docs/v4/status/P0-02-fix-test-log.txt`（已脱敏仓库路径）。
- 回归验证：原 137 项测试全部保留并通过，新增 8 项（build-case 4 项 + 版本语义 4 项），总数 145；未删除测试。
- 专项实测：配置优先级端到端（配置文件/`VIP_CONFIG`/`VIP_DB`/显式 `--db`）；`--offline` 不创建/不修改任何数据库；旧 `scripts/build_case.py` 在配置/环境指向数据库时无 `--db` 仍离线；MCP `initialize` 返回 `protocolVersion` 协商值、`serverInfo.version=PACKAGE_VERSION`；`vip run` 结果 `version=API_VERSION` 未变。
- 注：本补修未运行真实联网测试（无网络逻辑改动）；已有 `doctor --online` 行为与 P0-02 一致，其真实端点状态仍由 P1-01 处理。

## 联网结果（真实/模拟分开）

- 本补修无联网代码变更，未执行新的真实联网调用；模拟测试均为离线本地测试/夹具。
- 既有真实联网结论沿用 P0-02：`cninfo PASS`、`eastmoney_income PASS`、`eastmoney_price FAIL`（留给 P1-01），`doctor --online` 退出码 1；Tushare 未配置 `UNVERIFIED`。

## 数据及迁移（是否接触用户DB、备份、回滚）

- 未打开、未修改、未迁移默认路径及任何真实用户数据库；测试均使用临时目录/临时 SQLite。
- 未改变 `store.py` schema、哈希公式或默认数据路径；`--offline` 验证不会创建数据库；`build-case` 绑定归档时照旧通过 `Store` 打开指定/解析出的数据库。
- 无数据迁移/备份/回滚操作（数据库生命周期机制为 P0-03 范围）。

## 设计偏离 / ADR

- 无偏离阶段范围；无新增 ADR。实现决定：`vip build-case` 标准模式使用统一配置解析结果，`--offline` 显式豁免数据库；旧 `scripts/build_case.py` 通过调度 `vip.build_case` 保留旧“无 --db 即离线”语义，避免静默改变旧调用。
- 版本语义决策已记录于上表与 README；MCP `serverInfo.version` 改为包版本，MCP 协议版本仍由握手协商，API 版本 `3.0.0` 为兼容契约保持不变。若后续要改变 API 响应契约或协议版本策略，应另立 ADR。

## 已知财务模型局限与风险

- 本次未修改财务预测、DCF、IRR 或投资决策规则；P0-01 记录的 F-01~F-08 局限保持原状，待 P2 阶段处理。
- 版本值变更仅影响 MCP `serverInfo.version` 与新增 `doctor.model_version` 展示字段，不改变任何估值数值、决策或合成情景结果；`API_VERSION` 保持 `3.0.0` 以维持保存结果兼容。
- 测试通过不代表投资预测准确或可盈利；DEFER/人工审查边界不变。

## 下一任务建议

- 按任务要求关闭 P0-02 后进入 **P0-03**：数据库版本管理、迁移/备份恢复、`vip db` CLI、持久化完整性、工程测试规范与 CI 基线；不提前进入 P1-01，不修改东方财富接口。
- 后续 P0-03 将把本报告所述数据库 Schema 版本语义落实为 `CURRENT_SCHEMA_VERSION=1` 与旧库 `0→1` 事务化迁移，并补充相应文档/ADR。

## 阶段结论（PASS / BLOCKED / PARTIAL）

**PASS**（P0-02 补修）。配置缺陷已修复并有端到端回归测试；旧包装语义保留；`--offline` 明确可用；版本语义区分清晰并记录 MCP 3.0.0 的检查结论；145 项测试通过（1 项 PDF 可选跳过）；未改模型、未触真实库、未 push。
