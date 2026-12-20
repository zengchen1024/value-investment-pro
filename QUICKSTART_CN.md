# 中文快速开始

## 安装与验证
核心软件是独立可安装的 Python 包（`src/vip/`），Skill 独立位于 `skills/value-investing-pro/`。两者分开安装，数据默认位于 `~/.value-investing-pro/`，与安装目录分离。

在仓库根目录执行（Python 3.10+）：

```bash
python -m pip install -e .
python -m pip install -e ".[pdf]"     # 可选：安装 pypdf 用于文本型 PDF 提取
vip doctor
vip demo
python -m unittest discover -s tests -v
```

安装后提供 `vip` 命令和独立 MCP 入口 `vip-mcp`（等价于 `python -m vip` / `python -m vip.mcp_server`）。旧入口 `python scripts/vip.py`、`scripts/run.py`、`scripts/build_case.py`、`scripts/mcp_server.py` 等保留为兼容包装，安装软件包后仍可使用。

安装 Skill：把完整的 `skills/value-investing-pro` 文件夹复制到 Windows `%USERPROFILE%\.claude\skills\` 或 macOS/Linux `~/.claude/skills/`；WorkBuddy 可导入独立 Skill 压缩包 `value-investing-pro-workbuddy-skill.zip`（根目录为 `SKILL.md`，含 `references/`、`agents/`），或解压后选择包含 `SKILL.md` 的文件夹；本地安装、MCP 配置与验证见 `docs/WorkBuddy-INSTALL.md`。安装不等于联网验证。`pypdf` 只负责文本型 PDF 提取，不包含扫描件 OCR；未安装时对应测试会明确显示 skipped，而不是通过。默认免费路径无须理杏仁或其他付费 API。

联网自检：`vip doctor` 为离线检查，不打开也不创建正式数据库；`vip doctor --online` 始终使用临时数据库并在结束后删除，逐端点输出状态与错误详情，任一必需数据源失败时返回非零退出码。`TUSHARE_TOKEN` 未配置时可选 Tushare 标记为 `UNVERIFIED`。接口可能变化，须在自己的电脑复测。历史联网记录见 `tests/ONLINE-CHECK.json`。

## 配置优先级与数据路径
默认数据库为 `~/.value-investing-pro/research.sqlite3`（保持旧版兼容）。配置优先级统一为：**显式命令行参数 > 环境变量 > 本地配置文件 > 默认值**。

- 数据库：`--db PATH` > `VIP_DB` > 配置文件中的 `db_path` > 默认路径。
- 日志级别：`--log-level` > `VIP_LOG_LEVEL` > 配置文件中的 `log_level` > `INFO`。
- 配置文件路径：`--config PATH` > `VIP_CONFIG` > `~/.value-investing-pro/config.json`。配置文件是 JSON 对象，支持 `db_path`、`log_level`；相对 `db_path` 相对配置文件目录解析；不支持的键会报错。
- 密钥（如 `TUSHARE_TOKEN`）只从本机环境变量读取，不写入配置文件、Git、输出或日志。日志只写 stderr；stdout 保留给 CLI JSON 和 MCP JSON-RPC。

MCP 与 CLI 使用同一配置解析和同一套核心代码（`src/vip/v3/tools.py` 的 42 个工具）。MCP 默认读取 `VIP_DB`/`VIP_CONFIG` 等环境变量，也可通过 `vip-mcp --db/--config/--log-level` 或 `python -m vip.mcp_server` 显式传入。

## 数据库生命周期管理（`vip db`）
数据库管理命令面向人类使用者，**不通过 MCP 暴露**；研究 Agent 不得自行执行迁移、恢复等破坏性操作。Schema 版本使用 `PRAGMA user_version`：当前版本 3（新增持久化工作流 `workflows`、追加式阶段尝试 `workflow_stages`、内容寻址产物 `artifacts`；v2 已含首次/最近获取时间、持久化快照/事实 ID 与 run-快照绑定），已知旧库为 2、1 或 0（旧库可继续读写，仅在明确执行 `vip db migrate` 时经 0→1→2→3、1→2→3 或 2→3 升级）；空白库初始化为 3；未知 schema 或高于当前软件支持的库会被拒绝且不修改。

```bash
vip --db PATH db status
vip --db PATH db check
vip --db PATH db backup --out NEW_BACKUP_FILE
vip --db PATH db migrate --dry-run
vip --db PATH db migrate [--backup-out NEW_BACKUP_FILE]
vip db restore BACKUP_FILE --out NEW_DATABASE_FILE
```

`status`/`check`/`migrate --dry-run` 只读不修改数据库；备份使用 SQLite 在线备份 API 并生成含 schema 版本、软件包版本、时间、大小、SHA-256、完整性结果和表行数的 manifest；`migrate` 在任何真实修改前自动创建并验证备份，迁移在单个事务中执行，失败完整回滚，可重复运行；`restore` 校验 manifest、哈希、完整性与版本兼容性，只写入新路径，拒绝覆盖已有文件。详情见 `docs/v4/DB-MIGRATION.md` 与 README。

## 测试入口与 CI
离线确定性测试：`python scripts/run_tests.py`（不访问实时网络；`pypdf` 未安装时 PDF 测试明确 skipped，安装后执行）。联网自检单独运行 `vip doctor --online`，不纳入离线测试或 CI。声明支持 Python 3.10+，本地 P0-03 环境只有 Python 3.14.4，3.10 未在本地执行并已记录；`.github/workflows/ci.yml` 提供 3.10/3.14 离线测试矩阵及独立 PDF 可选任务（当前离线环境未实际运行该工作流）。

## 配置 MCP（推荐，非强制）
macOS/Linux（已安装软件包后）：

```bash
claude mcp add --transport stdio --scope user value-investing-pro -- vip-mcp
claude mcp list
```

Windows PowerShell：

```powershell
$python = (Get-Command python).Source
claude mcp add --transport stdio --scope user value-investing-pro -- $python -m vip.mcp_server
claude mcp list
```

本地服务通过 MCP 初始化、列举工具和实际工具调用的子进程测试，提供 42 个工具；支持截至 2025-11-25 的握手版协议，不保证每个客户端版本兼容。若 WorkBuddy 或 Claude Code 当前环境无法配置 MCP，直接使用 CLI；两者调用同一套代码。参考 `examples/mcp_config.template.json`；WorkBuddy 本地 MCP 配置示例见 `examples/workbuddy_mcp_config.json`，安装步骤见 `docs/WorkBuddy-INSTALL.md`（Windows 若找不到 `vip-mcp`，使用当前 Python 绝对路径并以 `-m vip.mcp_server` 启动）。

## 不依赖 AI 的采集与计算试运行

```bash
vip call collect_company examples/collect_catl.json
vip call download_recent_reports examples/download_catl.json
vip call get_snapshot examples/snapshot_catl.json
vip call calculate_financial_metrics examples/snapshot_catl.json
```

以上示例冻结 2026-12-18，便于与 V2.0 对照，不代表当前行情。第一条收集三张报表的映射字段、近期不复权行情、公告索引；第二条自动下载符合标题条件的近期定期报告；第三条按日期从原始响应重解析；第四条自动计算季度、TTM、FCF、利润率及报表勾稽。查看每一步错误、缺失和分页状态。默认不采集整个市场的数据。完整工具 schema 用 `vip tools` 查看；运行研究用 `vip run CASE.json --db PATH`。构建 Case 用 `vip build-case SPEC.json --out CASE.json [--db DB | --offline]`：标准研究模式使用统一配置解析出的数据库绑定证据，`--offline` 为不打开任何数据库的纯离线构建；旧 `scripts/build_case.py` 保持“不传 `--db` 即离线”的原有语义。软件包版本（4.0.0.dev0）、API 版本（3.0.0）、财务模型版本（2.1.0）、MCP 协议版本和数据库 Schema 版本（当前 3，已知旧库 2/1/0）彼此独立，详见 README。

## 研究模式、中文报告与并发安全
- 请求可显式填写 `research_mode`：`ordinary_research`（别名 `ordinary`，普通研究；自动跳过人工审核并明确披露，不认证积极行动）、`deep_research`（`deep`，深度研究；要求当前有效且无未解决 CRITICAL/MAJOR finding 的独立反方审查，不声称人工审核）、`formal_action_review`（`formal`，正式行动审核；拒绝 `allow_unreviewed:true`，必须由独立人工本地 `register-review` 且反方审查有效、确定性门槛全通过后才可能认证积极行动）。省略则保持旧兼容行为；不会伪造人工审批。
- 报告字段、表格、单位、百分比与 manifest 由程序生成：中文展示采用亿元、亿股、元/股、百分比（两位小数）；内部数值/单位与计算精度不变，manifest 同步保存规范单位 `unit` 与展示单位 `display_unit`，严格重算校验不降低。AI 叙事关键金额仍只能用 `{{field:<id>}}` 占位符。
- 同一数据库的工作流写操作（`start`/`resume`/提交假设或更新请求/反方审查提交与回应）使用简单独占锁；并发调用会立即明确报错拒绝（in progress），等待前一个操作完成后重试即可。不要通过删除锁文件绕过。

## 给 Claude Code 的首次指令

使用 `/value-investing-pro`，确认软件包已安装并用 `vip doctor` 自检。以 2026-12-18 为信息截止日，分析宁德时代 300750.SZ，成本 213 元，仓位 30%—50%，期限 1—3 年以上，十年复利目标，风险预算未知。先实际执行本地测试和数据工具；优先使用 MCP/CLI 数据管道，不得手工填入本可由程序取得的历史事实。保留原始数据、SQLite、证据匹配、预测输入、四种情景结果、独立重建审计及真实日志。商业研究和预测假设由模型负责；不得自行批准来源审核、经济审核或用户风险政策。机会成本必须重算其他独立研究案例。证据或风险不足时输出 DEFER，不得改动 Skill 以绕过门槛。导出完整研究目录和数据库以供复核。

## 必须理解的新纪律
- PDF 数字匹配不等于知道正确列、期间及合并口径；只有真正的独立审核才能记录语义确认。`examples/review_template.json` 是默认 UNKNOWN 的人工审核模板，不允许分析 Agent 自己生成通过记录。审核记录是本地声明，不是身份签名。
- 收入、现金流、资产负债等可由程序提取；复杂财报附注、加权股数、资本桥接、限制性资金等仍可能缺失。保留未知，不从 EPS 反算股数冒充独立证据。
- 目前实际实现沪深 A 股。港股、美股、北交所、完整市场历史数据库、自动扫描件 OCR、真实全市场回测、理杏仁/AKShare/BaoStock 适配器仍未实现。免费来源仅完成离线结构测试与抽样联网检查，接口可能变化，须在用户电脑复测。可选 Tushare 同样未完成联网验证。
- 数学计算通过不代表经济预测准确、能够跑赢市场或可以买卖股票。V3 研究结果的 DEFER 表示决策尚不能通过，不等于建议清仓或继续持有。

更详细的技术说明见 README、`skills/value-investing-pro/references/v3-data-pipeline.md`、`skills/value-investing-pro/references/v3-case-and-review.md`。
