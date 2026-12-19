# V4.0 实际工程基线盘点（BASELINE-ACTUAL）

- 盘点日期：2026-12-19（UTC 15:43）
- 目标分支：`dev`，盘点起点 HEAD：`d02779c3d83a15640d00bb032a95e71e660805b0`
- 盘点方式：只读检查源码/Git；所有测试与联网自检均在临时目录与临时 SQLite 中执行；未修改业务代码，未打开或迁移默认路径已有数据库，未 push。
- 依据：`docs/v4/00-START-HERE.md`、`01-VISION.md`、`02-ARCHITECTURE.md`、`03-DATA.md`、`04-FINANCE.md`、`05-WORKFLOW.md`、`06-BACKLOG.md`、`07-ACCEPTANCE.md`、`08-AGENT-RULES.md`、`09-STATUS-AND-ADR.md`、`10-BASELINE.md`，以及当前 HEAD 源码与实测结果。
- 说明：`10-BASELINE.md` 是历史材料，本文件只以当前源码与实跑结果为依据；两者差异见第 10 节。

## 0. 结论摘要

1. 当前 `dev` 工作区干净，内容 = V3.0.0 初始实现 + 12 项已提交的 V3 修复 + V4 设计文档（`docs/v4/`），无未提交修改。
2. 自动化测试实测 **114 项：113 通过、1 跳过（未安装可选依赖 `pypdf`）、0 失败、0 错误**，退出码 0；`python` 命令在当前 PATH 中不存在，需用 `python3` 或由宿主提供 `python`。
3. 联网自检（隔离临时库）实测：`cninfo` PASS，`eastmoney_income` PASS，`eastmoney_price` FAIL（`Remote end closed connection without response`，连续两次一致）；`doctor` 即使端点失败也返回退出码 0，必须检查逐项状态。
4. SQLite 只有 5 张表（`raw`、`facts`、`filings`、`runs`，以及首次使用时才创建的 `reviews`）；`PRAGMA user_version=0`，无迁移框架、无备份工具、无 WAL/busy_timeout。默认库路径当前存在一个 663552 字节文件（为此前 V3 联网冒烟在默认路径生成的产物），本阶段未打开、未迁移。
5. 与 V4.0 目标相比：**无**可安装包/`pyproject.toml`/`src/vip/`/`migrations/`/CI/`CLAUDE.md`；数据层缺少公司/证券主数据、修订关系表、持久化快照/指标、政策/持仓表；工作流状态机、断点恢复、程序化报告渲染、真实历史回测均未实现或仅部分实现。
6. 八项财务模型专项：F-01 **未实现**；F-02、F-03、F-04、F-05、F-06、F-07 **部分实现**；F-08（时点与桥接机制）**基本已实现**（有 F-03 口径保留与无精确日期限制）。各项证据见第 9 节。
7. 阶段结论建议：**PASS**（P0-01 盘点完成；后续 P0-02 需先补可安装包与迁移/备份框架；P1-01 需处理 `eastmoney_price` 端点失败；P2-01 需负责人提供 V2.1 历史资料，否则只能先固化现有 `catl_v2_regression.json`）。

## 1. Git 与工作区

实测命令与结果：

- `git branch --show-current` → `dev`
- `git rev-parse HEAD` → `d02779c3d83a15640d00bb032a95e71e660805b0`
- `git rev-parse origin/dev` → 同 HEAD（`d02779c...`）
- `git rev-parse upstream/dev` → `681755edfe4233958ef00adcd97ab3f0b8b772b8`（比 HEAD 少 1 个仅文档提交）
- `git status --short` → 空（工作区干净）
- `git remote -v` → `origin https://gitee.com/zengchen1024/value-investment-pro`；`upstream git@github.com:zengchen1024/value-investment-pro.git`

近期提交（新→旧）：

| Commit | 内容 | 类别 |
|---|---|---|
| `d02779c` | docs: add V4 engineering blueprint（11 文件，+365 行，仅 `docs/v4/`） | V4 文档 |
| `681755e` | docs(skill): split dense execution steps into scannable bullets | V3 修复 |
| `93f6392` | chore: ignore Python bytecode caches | V3 修复 |
| `9d253b1` | test(skill): add package contract and documented-workflow smoke tests | V3 修复 |
| `f1dcef4` | refactor(core): expand forecast, reconstruction and compute for auditability | V3 修复 |
| `68e6a74` | docs: fix stale references, orphan legacy note and bank example ticker | V3 修复 |
| `2523260` | docs(verify): record successful live provider smoke check | V3 修复 |
| `0c692e9` | fix(primary): carry statement units across pages and disambiguate rows by line | V3 修复 |
| `06c10ba` | feat(case): add build_case scaffold generator | V3 修复 |
| `934fa4d` | docs(skill): state that DEFER is the expected output without human review | V3 修复 |
| `7c59199` | fix(imports): make scripts importable as a package | V3 修复 |
| `789b802` | feat(tools): default optional arguments and report exact schema errors | V3 修复 |
| `238f743` | fix(mcp): reject malformed JSON-RPC params instead of crashing | V3 修复 |
| `f17a2c1` | init（V3.0.0 基线） | 初始 |

**现有 V3 修复证据（Claude Code 已完成项）**，均保留在 `dev` 历史中，未回退：

1. MCP 非法 `params` 不再崩溃：`scripts/mcp_server.py` 返回 `-32602`/`-32603`，回归测试 `test_v3.V3.test_mcp_malformed_params`。
2. 工具可选参数默认值 + 精确参数错误：`scripts/vip3/tools.py`（`obj()` 仅把无 `default` 的属性列为 required；`validate_arg` 报告参数路径与 missing/unexpected），测试 `test_tool_arg_defaults_and_errors`。
3. 包导入：`scripts/__init__.py`、`scripts/vip3/__init__.py` 引导 `sys.path`，`import scripts.vip3.pipeline` 可用，测试 `test_package_imports`。
4. 预期 DEFER 说明：`SKILL.md` 控制规则第 8 条。
5. `build_case` 脚手架：`scripts/build_case.py`（紧凑 spec→10 年驱动行、证据 ID 解析、四情景 forecast+独立重建预校验、未解决 provenance 保持空 evidence_ids）+ `tests/test_build_case.py`（5 项）。
6. PDF 原始行提取：`scripts/vip3/primary.py` 按阅读顺序跨页继承“单位：X”，支持 `claim.line` 消歧；实测宁德时代 2026 Q3 报告资产总计行 `verify_primary_claim` 返回 `NUMERIC_MATCH`（记录于 `tests/ONLINE-CHECK.json` 与提交 `0c692e9`）。
7. 联网证据记录：`tests/ONLINE-CHECK.json` 保留原始沙箱 DNS 失败记录，并增加 2026-12-19 本地联网检查（doctor 三项 PASS、480 条事实/40 期、下载 2026 Q3 报告 PDF、assets 行 NUMERIC_MATCH）。注意该记录是当时快照，今天 `eastmoney_price` 已 FAIL（见第 5 节）。
8. 文档一致性、示例 ticker（`000333.SZ`）、legacy 参考挂接：`68e6a74`。
9. 核心函数可读性重构：`engine.forecast`、`independent.reconstruct`、`pipeline.compute`，输出逐位一致（`f1dcef4`）。
10. Skill 契约测试：`tests/test_skill_contract.py`（6 项）；`.gitignore` 忽略 `__pycache__`。

## 2. 运行环境与依赖

- Python：`python3 --version` → `Python 3.14.4`；`command -v python` 退出码 1（当前环境无 `python` 命令）。`docs/v4/07-ACCEPTANCE.md` 中的 `python ...` 命令在本机需替换为 `python3` 或由宿主提供 `python`。
- 数据库库：SQLite 3.46.1（Python 内置 sqlite3）。
- Git 2.53.0；平台 Linux 7.0.0-48-generic x86_64。
- 依赖定义：无 `pyproject.toml`/`setup.py`/`setup.cfg`/锁文件；唯一需求文件 `requirements-pdf.txt` 内容为 `pypdf>=5,<8`（可选）。本环境 `importlib.util.find_spec('pypdf')` 为 `False`。
- 其他目录/配置文件：未发现 `CLAUDE.md`、`.claude/`、`migrations/`、`.github/`、`.gitlab-ci.yml`、`Makefile`、`LICENSE`。仅有 `.gitignore`（`__pycache__/`、`*.pyc`）。
- 模块加载方式：`scripts/vip.py`、`run.py`、`mcp_server.py` 等以脚本方式执行时，Python 自动把 `scripts/` 放入 `sys.path[0]`；`scripts/__init__.py` 与 `scripts/vip3/__init__.py` 在被作为包导入时主动插入 `scripts/` 目录。无配置对象、无日志模块、无依赖注入。

## 3. 当前目录与 V4 目标模块映射

当前 `scripts/` 共 22 个 Python 文件、`tests/` 6 个测试文件（合计 2050 行，按 `wc -l`）。

| 当前文件 | 当前职责 | V4 目标归属 | 对照说明 |
|---|---|---|---|
| `scripts/engine.py` | 统一 10 年预测、DCF/IRR、风险函数、三态决策（V2.1/V3 共用） | financials / valuation / portfolio(risk) | 功能集中在一个文件；无模型版本字段；F-01~F-07 缺口见第 9 节 |
| `scripts/analytics.py` | reverse_dcf、multibagger、wealth、portfolio_stress、sensitivity | valuation / portfolio / diagnostics | 纯诊断计算，无证据绑定 |
| `scripts/validate.py` | 旧 V2.1 证据对账、季度/TTM、opportunities 比较 | legacy + workflows（opportunities 仍被 `pipeline.evaluate` 使用） | `opportunities` 是 V3 机会成本门依赖；其余为 legacy |
| `scripts/audit.py` | 旧 V2.1 第二路径 DCF/报表审计（含 terminal 占比、负 NWC flag） | audit（legacy） | **仅 `legacy_run.py` 使用；V3 `run.py` 不使用其 flags** |
| `scripts/legacy_run.py` | V2.1 完整运行器，仅回归，决策强制 DEFER | legacy | 测试 14 项（`test_pipeline.py`）依赖 |
| `scripts/build_case.py` | 由紧凑 spec 生成并预校验 V3 case JSON | workflows 辅助工具 | 本次 V3 修复新增；不编造经济假设 |
| `scripts/vip.py` | CLI：tools/call/import-vendor/import-local-facts/register-review/export-raw/doctor | interfaces | 全局 `--db` 须在子命令前 |
| `scripts/run.py` | V3 研究运行入口（`evaluate`） | interfaces / workflows | 仅同步一次运行，无阶段/恢复 |
| `scripts/mcp_server.py` | 本地 stdio MCP server（initialize/ping/tools/list/tools/call） | interfaces | 29 工具复用 `tools.py`；无 auth |
| `scripts/demo_v3.py` | 离线合成端到端演示（临时库，返回 DEFER） | tests / demo | 固定“SYNTHETIC ONLY” |
| `scripts/vip3/store.py` | SQLite 建表、原始字节/事实/运行存取、哈希校验 | storage | 5 表，见第 6 节 |
| `scripts/vip3/providers.py` | CNINFO/Eastmoney 固定域名 HTTP 适配器、解析、PDF 提取 | providers / etl | 单次重试、固定超时；无 media_type |
| `scripts/vip3/tushare_adapter.py` | 可选 Tushare 第二来源（HTTPS POST，token 仅环境变量） | providers | 无真实 token，未实测 |
| `scripts/vip3/localfacts.py` | 显式单位本地 CSV 解析（origin=local） | etl | 本地导入不算原始证据 |
| `scripts/vip3/data.py` | 字节重解析校验、快照冲突、季度/TTM/FCF/balance、screen | etl / financials / discovery | 快照与指标均即时计算，不落表 |
| `scripts/vip3/primary.py` | 官方 PDF 索引绑定、页码/行号数字匹配、跨页单位上下文 | etl / evidence | 无语义确认；扫描件/折行不支持 |
| `scripts/vip3/independent.py` | Decimal 独立重建报表 + 反向折现 + IRR 校验 | audit | 数学审计；`economic_assumptions: NOT_CERTIFIED` |
| `scripts/vip3/pipeline.py` | materialize、review 注册/读取、compute、evaluate 门控与决策 | workflows / application services | 单次同步；review 表懒创建 |
| `scripts/vip3/backtest.py` | 显式证券池/总回报的 walk-forward 模拟器 | backtest | 无历史时点库，需外部输入 |
| `scripts/vip3/tools.py` | 29 工具注册表 + 参数校验，CLI/MCP 共用 | interfaces / application services | 自定义轻量 schema，不是完整 JSON Schema |
| `scripts/__init__.py`, `scripts/vip3/__init__.py` | `sys.path` 引导，支持作为包导入 | packaging（临时） | 目标是 `src/vip/`，此处仅为兼容 |
| `references/*.md`（7 个） | 研究框架、模型契约、报告模板、V3 case 契约、V3 数据管道等 | skills / docs | `evidence-and-schema.md` 为 V2.1 legacy |
| `SKILL.md`, `README.md`, `QUICKSTART_CN.md`, `CHANGELOG.md`, `agents/openai.yaml` | Skill 使用说明与宿主元数据 | skills / docs | V4 目标为独立软件 + 薄 Skill，当前脚本仍在 Skill 目录内 |
| `examples/`, `tests/` | 示例、合成夹具、回归夹具、测试 | tests / examples | `tests/RESULTS.txt` 为旧 98 项历史记录 |

不存在：`src/vip/`、`pyproject.toml`、`migrations/`、`skills/value-investing-pro/`、配置模块、日志模块、CI 配置、备份脚本。

## 4. 自动化测试实测

主命令（`PYTHONDONTWRITEBYTECODE=1` 仅为避免产生缓存）：

```
python3 -m unittest discover -s tests -v
```

- 退出码：`0`
- 结果：`Ran 114 tests in 0.521s`，`OK (skipped=1)`
- 统计：113 passed，1 skipped，0 failed，0 errors（日志：`docs/v4/status/P0-01-test-log.txt`，已脱敏个人绝对路径）
- 跳过项：`test_v3_adapters.AdapterTests.test_pdf_parser_real_blank`，原因 `optional pypdf not installed`。安装 `pypdf` 的隔离环境此前可 114 项全过；本环境未安装，不能把该项记为当前通过。
- 发现一条非失败告警：Python 3.14 报 `SyntaxWarning: invalid escape sequence`，位置 `tests/test_v3.py:105-106`（测试字符串 `'missing=\['`）。不导致失败，记录为 backlog 小项，本阶段不改代码。

分模块用例数（`grep -c "def test_"`）：

| 测试文件 | 用例数 | 覆盖范围 |
|---|---|---|
| `tests/test_engine.py` | 31 | V2.1/V3 共用引擎：预测、DCF/IRR、桥接、终值、风险门、CATL V2.0 回归数值 |
| `tests/test_pipeline.py` | 14 | legacy V2.1 运行器、对账、机会成本、诊断函数 |
| `tests/test_v3.py` | 45 | V3 store/篡改检测/快照冲突/主数据/审查流程/MCP/回测/工具默认值 |
| `tests/test_v3_adapters.py` | 13 | 适配器 mock、Tushare、本地 CSV、PDF 主行/跨页单位、行情、公告索引 |
| `tests/test_build_case.py` | 5 | case 脚手架、插值、provenance 阻断、校验错误、CLI roundtrip |
| `tests/test_skill_contract.py` | 6 | SKILL.md frontmatter/链接/命令路径、29 工具注册表、示例安全默认值、demo/run/tools 冒烟 |

其他入口实测（隔离临时库/临时目录）：

| 命令 | 退出码 | 实测结果 |
|---|---|---|
| `python3 scripts/demo_v3.py` | 0 | `dataset=SYNTHETIC ONLY`，四情景 `independent_audit` 全 PASS，decision=`DEFER` |
| `python3 scripts/run.py examples/v3_case.json --db <temp>` | 0 | `version=3.0.0`，decision=`DEFER`；gates：return/margin PASS，其余 5 项 UNKNOWN（无证据库） |
| `python3 scripts/vip.py --db <temp> tools` | 0 | 29 个工具及 schema |
| `python3 scripts/build_case.py --help` | 0 | 可用 |
| `python3 scripts/vip.py --db <temp> doctor` | 0 | `version=3.0.0`，`python=3.14.4`，`tools=29`，`pypdf_available=false`，`online=NOT_TESTED` |
| MCP stdio `initialize` + `notifications/initialized` + `tools/list` | 0 | 协议版本 `2025-11-25`，serverInfo `value-investing-pro 3.0.0`，29 工具 |

旧测试兼容：`test_engine.py`、`test_pipeline.py` 全部通过，`legacy_run.py` 仍可运行且只用于回归；生产入口 `run.py` 只走 V3。历史 `tests/RESULTS.txt` 记录的 98 项是旧版本记录，当前实测为 114 项，不以此推断旧功能变化。

证据层级（按 07-ACCEPTANCE）：本轮为 A（本地单元测试）+ 部分 B（mock/固定格式夹具）；C 见第 5 节；无 D/E 级证据。

## 5. 联网自检实测

真实联网命令（临时数据库，路径参数化，不接触默认库）：

```
python3 scripts/vip.py --db <temp_dir>/doctor_online.sqlite doctor --online
```

- 退出码：`0`
- 结果（2026-12-19，重复两次一致，见 `docs/v4/status/P0-01-online-check.json`）：
  - `cninfo`：PASS（宁德时代 300750.SZ 公司列表匹配成功，归档 raw_id `d52c7b6...`）
  - `eastmoney_income`：PASS（1 个快照，`complete_pages=true`）
  - `eastmoney_price`：**FAIL**，`Remote end closed connection without response`
- 重要接口行为：`doctor` 在单个端点失败时仍返回退出码 0，只把错误写在 `online.<name>.status`；调用方/CI 必须检查逐项状态而不是只看退出码。
- `eastmoney_price` 使用的固定端点为 `https://push2his.eastmoney.com/api/qt/stock/kline/get`（`scripts/vip3/providers.py:65`），请求间隔/超时/重试逻辑见 `providers.py:8-19`（timeout=20s，单次重试 1s）；连续两次被远端断开，属 P1-01 需处理的真实源可用性问题，不应靠合成数据掩盖。
- Tushare：无 `TUSHARE_TOKEN`，未做真实调用；仅离线/模拟测试覆盖（`test_ts_income_and_units`、`test_ts_parent_statement_rejected`、`test_ts_secret_missing`、`test_ts_share_units_and_percentile`）。
- PDF 路径：当前环境未安装 `pypdf`，真实 PDF 提取不可复现；`tests/ONLINE-CHECK.json` 记录了 2026-12-19 另一时点联网通过（含 2026 Q3 报告下载 588939 字节与 assets 行 `NUMERIC_MATCH`）。但该记录不能替代本轮实测，且 `eastmoney_price` 当时 PASS、本次 FAIL，说明端点稳定性会变化。
- 模拟数据明确标识：测试夹具为 `fixture/local`，演示为 `SYNTHETIC ONLY`，均不作为真实行情或投资结果。

## 6. SQLite 结构、数据路径与迁移风险

### 6.1 生成 schema（隔离临时库实测）

- `PRAGMA user_version` = `0`
- `PRAGMA journal_mode` = `delete`
- 连接级 `PRAGMA foreign_keys=ON`（`scripts/vip3/store.py:18`）；未设置 `busy_timeout`、未启用 WAL。
- 表与索引（`sqlite_master` 实测）：

| 对象 | 定义要点 |
|---|---|
| `raw` | `id TEXT PK`，`provider,kind,symbol,url,retrieved,origin,digest`，`body BLOB NOT NULL`；无 media_type/文件落盘路径；`id = sha256(canonical([provider,kind,symbol,url,origin,digest]))`；上限 50MB（`store.py:29-33`） |
| `facts` | `id TEXT PK`，`raw_id TEXT REFERENCES raw(id)`，`symbol,metric,period,published,scope,unit,value REAL,raw_value TEXT,raw_unit TEXT,locator TEXT`；`id = sha256(canonical([raw_id, fact]))`（`store.py:36-41`）；无 currency、period_start、mapping/formula 版本、company_id/security_id |
| `filings` | `id TEXT PK`（公告 ID），`raw_id REFERENCES raw(id)`，`symbol,published,title,url`（`store.py:23`、`providers.py:73-74`） |
| `runs` | `id TEXT PK`（内容哈希），`symbol,cutoff,body BLOB,created`；body 为 `canonical({case,result})`（`store.py:46-49`）；无阶段/状态/attempts/代码版本字段 |
| `reviews` | `case_id TEXT PK, body BLOB, digest TEXT`；**不在 `Store.__init__` 中创建**，首次调用 `review_db()`（注册/查询 review）时才 `CREATE TABLE IF NOT EXISTS`（`pipeline.py:41-56`） |
| `fact_lookup` | `ON facts(symbol,metric,period,published)` |

### 6.2 数据存储路径与覆盖规则

- 默认路径：`VIP_DB` 环境变量，否则 `~/.value-investing-pro/research.sqlite3`（`scripts/vip.py:9`）；`run.py:4,9` 与 `mcp_server.py:5,41` 复用同一 `default_db()`。
- CLI 覆盖：`vip.py --db PATH <subcommand>`（全局参数位于子命令之前，`vip.py:12`）；`run.py CASE --db PATH`（`run.py:9`）。`Store(path)` 自动创建父目录（`store.py:16`）。
- MCP：只读取环境变量 `VIP_DB`，**没有** `--db` 参数。
- 本地/测试：测试和 `demo_v3.py` 均使用 `tempfile` 临时库，不写默认路径。
- 当前环境默认路径：存在 `~/.value-investing-pro/research.sqlite3`（663552 字节）。本阶段只做 `stat` 检查，**未打开、未读取内容、未迁移**；该文件为此前 V3 联网冒烟在默认路径生成，不是正式持仓/研究库，是否保留或清理请负责人决定。

### 6.3 迁移与备份风险

1. **无 schema 版本与迁移机制**：`user_version=0`，初始化只有 `CREATE TABLE IF NOT EXISTS`（`store.py:19-25`）。V4 新增列/表/索引时，对已有库不会自动升级，旧代码/新代码混用无版本判别。
2. **身份哈希绑定解析结果**：`facts.id` 依赖 `raw_id` 与解析出的 fact 全部字段；`runs.id`/review `case_id`/bundle digest 绑定 case、原始快照和结果。修改单位换算、映射字段、解析器或 case 结构会生成不同 ID，并使既有 `reviews`（`bundle_sha256` 不匹配）与机会成本重算静默失效。这是设计上的防篡改特性，但迁移时必须保留旧 ID 或显式版本化。
3. **`reviews` 表懒创建**：旧库在未使用 review 前无该表；备份/校验脚本若假定五表固定存在会误判。
4. **无备份/恢复/完整性检查工具**：仓库无 backup/restore CLI，也无迁移前副本流程；仅能在测试外自行复制 SQLite 文件。
5. **原始字节以 BLOB 存在主库内**：单条上限 50MB（`store.py:30`）；长期积累 PDF 响应会使数据库膨胀、备份变慢。原始文件没有独立内容寻址目录。
6. **并发/事务**：只使用默认短事务与 `PRAGMA foreign_keys=ON`；无 `busy_timeout`、无 WAL；多进程同时写入（例如 MCP + CLI 共用同一 `VIP_DB`）可能触发 `database is locked`。`INSERT OR IGNORE` 的幂等依赖内容哈希。
7. **无外键级联/无删除路径**：`facts`、`filings` 外键指向 `raw` 但无 `ON DELETE` 规则；代码只追加不删除，迁移时不能假设可随意重建 `raw`。
8. **运行结果与模型版本**：`runs` 只存 `{case,result}` JSON，不单独保存模型/策略版本、代码版本、阶段与日志；在 P0-03 建立迁移框架时必须同时规划 run/case 的版本字段，避免旧 run 无法解释。

## 7. CLI 与 MCP 接口清单

### 7.1 CLI 入口

| 入口 | 用法 | 说明 |
|---|---|---|
| `scripts/vip.py` | `python3 scripts/vip.py [--db PATH] {tools,call,import-vendor,import-local-facts,register-review,export-raw,doctor [--online]}` | 29 工具统一调度、本地导入/导出、人工 review 注册、环境自检 |
| `scripts/run.py` | `python3 scripts/run.py CASE.json [--db PATH] [--alternative-run-id ID ...]` | V3 研究评估，保存 run，异常时输出 `{error, decision: DEFER}` 且退出码 2 |
| `scripts/build_case.py` | `python3 scripts/build_case.py SPEC.json --out CASE.json [--db PATH]` | 生成并预校验 case；不编造假设 |
| `scripts/demo_v3.py` | `python3 scripts/demo_v3.py` | 合成演示，必须 DEFER |
| `scripts/mcp_server.py` | `python3 scripts/mcp_server.py`（stdio） | MCP 服务，`VIP_DB` 决定库路径 |
| `scripts/legacy_run.py` | `python3 scripts/legacy_run.py CASE.json` | V2.1 回归运行器；决策强制 DEFER，禁止用于正式决策 |

异常约定：`vip.py`/`run.py` 捕获异常后输出 JSON（含 `status:ERROR` 或 `error`、`decision:{action:DEFER, automatic_trade:false}`），退出码 2。

### 7.2 MCP 接口

- 传输：本地 stdio，逐行 JSON-RPC 2.0；单条消息上限 10,000,000 字符；`params`/`arguments` 非对象返回 `-32602`，未知异常返回 `-32603`（`mcp_server.py`）。
- 协议版本：支持 `2024-11-05`、`2025-03-26`、`2025-06-18`、`2025-11-25`；客户端请求不支持版本时回退到 `2025-11-25`（`mcp_server.py:8,22`）。实测 initialize 返回 `2025-11-25`。
- 方法：`initialize`、`notifications/initialized`、`ping`、`tools/list`、`tools/call`；未实现 resources/prompts/采样等扩展；无认证/授权；无 `register-review`、导入/导出工具（人工操作只走 CLI）。
- 工具清单（29，同 CLI registry，按功能分组）：
  - 采集：`get_company_profile`、`get_financial_statements`、`get_stock_price`、`get_announcements`、`download_filing`、`collect_company`、`download_recent_reports`、`collect_optional_tushare`、`get_market_universe`
  - 归档与证据：`read_filing_page`、`get_snapshot`、`calculate_financial_metrics`、`find_primary_rows`、`suggest_primary_claims`、`verify_primary_claim`、`get_valuation_history`
  - 模型与决策：`prepare_evidence`、`run_financial_model`、`run_research`、`get_research_run`、`compare_opportunities`
  - 诊断计算：`run_reverse_dcf`、`run_multibagger_test`、`run_portfolio_stress`、`run_wealth_scenario`、`calculate_roic`
  - 发现/回测：`screen_stocks`、`run_backtest`、`backtest_from_archive`
- 参数 schema：自定义轻量结构（`type`、`enum`、`required`、`additionalProperties` 及扩展 `default`），`scripts/vip3/tools.py:9,60-74`；不是完整 JSON Schema，也不含 `schema_version`。
- 返回：`tools/call` 把 Python 结果 JSON 序列化进 `content[0].text`，失败设置 `isError:true`；无统一响应信封（`schema_version/status/warnings/errors/artifact_ids`）。

### 7.3 输出信封现状

`run.py`/`run_research` 返回键：`version, case_sha256, bundle_sha256, data, missing_baseline_provenance, scenarios, independent_audit, gates, comparison, alternatives, decision, sensitivity, warnings, run_id`。其中 `version="3.0.0"` 是唯一版本字段；无统一 `status/errors/artifact_ids/schema_version`，错误以抛异常/CLI 包装体现。其他工具多为各自 ad-hoc dict（有的带 `status/warning`，有的只有数据或列表）。

## 8. V4.0 设计对照矩阵

状态口径：**已实现**（当前代码具备且实测/测试覆盖）、**部分实现**（有基础但缺关键契约/测试）、**未实现**（无对应实现）、**无法确认**（缺外部资料/无法在当前环境验证）。

### 8.1 架构与工程（02/06 P0）

| V4 要求 | 状态 | 证据与缺口 |
|---|---|---|
| 可安装 Python 包（`src/vip/`、`pyproject.toml`）与独立 Skill | 未实现 | 只有 `scripts/` 平铺脚本，靠 `sys.path` 引导；Skill 与代码同目录 |
| 模块化单体、清晰模块边界与依赖方向 | 部分实现 | `vip3` 与 `engine/validate/analytics` 混用顶层模块导入，`pipeline` 函数内导入 `validate`；无端口/适配器抽象、无 DI |
| CLI 与 MCP 复用同一应用服务 | 已实现 | `vip.py` 与 `mcp_server.py` 都调用 `vip3.tools.invoke()`，测试覆盖同参数结果 |
| 配置、日志、数据目录分离 | 部分实现 | 仅 `VIP_DB`/`TUSHARE_TOKEN` 环境变量与 `--db`；无配置文件、无日志模块；原始文件存库内 BLOB；无报告/备份目录约定 |
| 统一响应契约（schema_version/status/warnings/errors/artifact_ids） | 未实现 | 见 7.3；`evaluate` 返回键固定但非统一包络，工具返回形态不一 |
| 错误分类（输入/数据缺失/网络/会计不适用/审计失败） | 部分实现 | 全部 `ValueError`/异常字符串，CLI 统一包为 DEFER；无结构化错误类型 |
| 旧入口兼容到迁移验收 | 已实现 | `vip.py`、`run.py`、`legacy_run.py`、`build_case.py`、测试契约均可用 |
| 版本化契约与 Git/CI 规范 | 未实现 | 无 CI、无契约版本号、无 schema 迁移版本；仅 CHANGELOG 与 git 历史 |

### 8.2 数据平台（03）

| V4 要求 | 状态 | 证据与缺口 |
|---|---|---|
| Bronze 原始层：字节、哈希、来源、时间、origin | 已实现 | `raw` 表含 digest/url/retrieved/origin/body；`store.raw()` 校验哈希与身份（`store.py:34-35`）；缺 media_type、脱敏 URL 字段、独立文件归档 |
| Silver 事实：metric/scope/单位/期间/披露/定位/转换版本 | 部分实现 | `facts` 表 + raw_value/raw_unit + locator；缺 currency、period_start、mapping_version、company/security 外键；本地导入 origin=local 可混入同一 facts 表 |
| 修订/revisions 实体 | 部分实现 | 事实只追加、同一 `(metric,period,scope,unit)` 按最新 `published` 选值、同日冲突拒绝（`data.py:19-34`）；无 revisions 表、无替代关系与修订原因、跨源差异只记冲突 |
| 价格/公司行动 | 部分实现 | 只有不复权日收盘 `close` (`unadjusted_close`)；无复权/分红/拆股事件/总回报；无证券主数据 |
| 公告/filings | 部分实现 | 公告索引与 PDF 下载、filing_id/url 校验；无报告类型、公告生效时间、公司 ID |
| 持久化 snapshots / metrics（快照与指标可复算） | 未实现 | `snapshot()`/`metrics()` 即时计算，不落表；bundle digest 在 run 结果中，但无 snapshot_id、metric_version、formula_id、输入事实 ID 列表表 |
| runs/stages 状态与幂等键 | 部分实现 | `runs` 存完整 case+result 哈希与时间；无 stages、状态机、尝试次数、输入输出产物 ID、代码版本、断点恢复；相同请求重复运行会额外写库但内容哈希相同 |
| reviews 契约 | 部分实现 | 独立 CLI 注册，绑定 case_sha256 + bundle_sha256，本地声明非身份认证（`pipeline.py:41-56`）；无 reviewer_role/severity/reviewed_at 结构，judgments 只覆盖 quality/fatal_risk_absent；无独立审查 Agent 流程 |
| policy/positions 持久化 | 未实现 | 风险政策仅存在 review JSON 内，无用户政策/持仓表与生效版本 |
| forecasts/valuations/reports 产物与 manifest | 部分实现 | 预测/估值/敏感性都嵌在 run JSON；无 report manifest、字段 ID 校验、程序化报告渲染 |
| 时间语义（报告期/披露/获取/生效分离，vintage） | 部分实现 | 事实有 period/published，查询按 cutoff 过滤二者，raw 有 retrieved；无 vintage_unverified 标记字段、无公告未来生效时间、Tushare/Eastmoney 修订不可认证（文档已披露） |
| 数据规范（缺失不为零、单位、TTM 同口径） | 部分实现 | 缺省值不补零（测试 `test_missing_null_not_zero`）、单位显式换算、TTM 公式与单季差分有测试；但无公司/证券分离、无期间起点、缺映射版本 |
| 数据源适配器（CNINFO/Eastmoney/Tushare） | 部分实现 | 固定域名、HTTPS、拒绝重定向、20s 超时、有限分页/速率；本轮 `eastmoney_price` 真实失败；Tushare 未真实测试；无离线真实格式样例库（仅测试内联夹具） |
| 迁移/备份框架（user_version、事务升级、回滚） | 未实现 | 见 6.3 |

### 8.3 财务与估值（04，另见第 9 节 F 表）

| V4 要求 | 状态 | 证据与缺口 |
|---|---|---|
| 持续经营非金融企业 10 年四情景模型 | 部分实现 | `engine.forecast` 实现共享基年 + 十年 + bear/base/bull/stress + 独立重建；F-01~F-07 缺口未修 |
| 年报/预测三表逐年勾稽 | 部分实现 | 资产负债表恒等式与现金滚动有校验（`engine.py:121-122`；测试 `test_forecast`）；无完整三表、无投资资产/受限现金/加权股数滚动 |
| 明确模型适用范围与不适用阻断 | 部分实现 | 文档声明不支持金融/重组；代码无显式“模型不适用”判定；`exit_pe` 对亏损企业有拒绝（`engine.py:143`） |
| 独立审计（原始输入重建、故障注入） | 部分实现 | `independent.py` Decimal 重建 + 反向折现，验证与主模型一致（测试 `test_independent`、`test_independent_correlated_tamper`、`test_independent_bridge_tamper`）；但与主模型共用同一经济公式（文档承认），无跨模型/多缺陷注入矩阵；旧审计 flags 未接入 V3 |
| 估值区间/敏感性/反方/证伪 | 部分实现 | `sensitivity` 5×4 网格；case 要求 `scenario_rationales`；无程序化摘要/区间渲染；`evaluate` 无终值占比/NWC 负值警示 |
| 参数政策来源与假设说明 | 部分实现 | `baseline_provenance` 要求每个基年/桥接/价格字段有 kind/rationale/evidence_ids；阈值（wacc/required_return/margin/exit_pe）无独立政策对象/版本，只是 case 字段 |
| 安全边际/目标回报为政策参数 | 部分实现 | `required_return`/`margin` 由 case 提供；`decide` 仅按数值门槛比较，无政策来源/版本强制 |

### 8.4 工作流、报告、组合、回测（05）

| V4 要求 | 状态 | 证据与缺口 |
|---|---|---|
| 可恢复标准工作流（阶段/状态/PENDING/RUNNING/PASSED/FAILED/NEEDS_REVIEW/SKIPPED/恢复） | 未实现 | `evaluate` 单次同步从 case 到决策；无 run 状态表、阶段产物、输入变更失效、恢复命令 |
| AI 交接契约（结构化假设、证据 ID、反方、证伪、独立审查 Agent） | 部分实现 | case JSON 有 provenance、scenario_rationales、primary_claims；无结构化变量/情景区间/失效条件字段；无独立审查 Agent/复审绑定 |
| 程序生成报告 + AI 文本 + manifest/数字校验 | 未实现 | 仅 `references/report-template.md` 文档模板；无 render/manifest/字段 ID 校验；报告由 AI 手写 |
| 筛选/Discovery | 部分实现 | `screen_stocks` 对用户给定证券池按已存档年度事实做净利率/FCF 初筛，缺失/冲突 UNKNOWN，返回 evidence_ids；无覆盖率/候选归档/全市场库 |
| 机会成本/组合政策（P4-02） | 部分实现 | `compare_opportunities` 从存储 run ID 重算候选并校验同币种/截止日/期限/复核状态，至少 2 个独立候选；风险政策仅在 review 中，无持久政策/持仓表；组合压力仅为单资产权重×跌幅计算 |
| 回测与学习（P5） | 部分实现 | `backtest.simulate` 强制 `total_return`、显式历史 universe/scores/returns/退市收益/费用，检查未来信息；`backtest_from_archive` 从存档派生分数；无历史时点库、真实退市/总回报数据、预测复盘工具 |
| 人工审查与 DEFER 语义 | 已实现 | source/economic/quality/fatal/opportunity/return/margin 三态门；无人工 review 恒为 UNKNOWN → DEFER；agent 自填布尔被忽略（`test_ai_flags_ignored`、`test_fake_opportunity_ignored`）；`automatic_trade=false` |

## 9. 八项财务模型专项（F-01~F-08）

测试依据：以下“现有测试”均来自当前 `tests/` 实跑通过项；未列出的专项断言当前不存在。

### F-01 非经营收益现金化 — **未实现（仍有问题）**

- 现状：`investment_income`（税前非经营收益）加进利润 `net_income = (ebit − interest + investment_income) × (1 − tax)`（`engine.py:107`），同时把税后 `investment_income` 全额加进现金 `cash = ... + after_tax_investment_income`（`engine.py:113-116`）。`investments` 资产账面在整个十年保持不变（`row['investments'] = previous['investments']`，`engine.py:126`），`model-contract.md:5` 明确假设“unchanged non-operating investments”。
- 问题：未区分现金利息、投资分红、权益法收益、未实现公允价值变化、处置收益及现金对价；权益法收益或未实现收益会同时增加利润和现金却不增加/不减少投资资产，形成虚假现金流；投资分红未冲减投资账面，存在重复计收益；没有投资资产滚动/现金化比例。无对应测试。
- 结论：需 P2-02 按 F-01 设计拆分非经营收益类型并建立现金化/投资资产滚动模型与测试（“无现金权益法收益 100、投资资产增加 100、现金不增加”）。

### F-02 动态经营现金 — **部分实现（主要缺失）**

- 已有：`bridge` 含 `restricted_cash`、`operating_cash`，DCF 桥接中一次性扣除且检查 `restricted_cash + operating_cash <= cash`（`engine.py:43-46`）；`minimum_cash` 逐年现金下限校验（`engine.py:120`）；相关测试 `test_cash_overlap`、`test_buyback_liquidity`、`test_bridge_mismatch`。
- 缺口：`operating_cash`/`restricted_cash` 是用户填死的基年数值，不随成本、经营周转或储备月数滚动，也不在十年间单独追踪受限现金；预测期现金只有一个总额，不区分经营现金/受限现金/超额现金；`minimum_cash` 是单一外生数字，未与经营成本/月数联动；测试中也没有“收入/成本翻倍检验动态储备、FCFF、流动性、退出桥接一致”的场景。
- 结论：P2-02 需实现动态经营现金与受限现金滚动，并防止必要储备重复计入非经营资产或 FCFF。

### F-03 退出估值口径 — **部分实现（两个互斥模式未建立）**

- 已有：DCF 企业价值 + 非经营桥接计算 `net_nonoperating = cash − restricted_cash − operating_cash + investments − debt − minority_value − other_claims` 与 `per_share`（`engine.py:39-49`）；退出 PE 应用于期末模型 EPS 得 `exit_price`（`engine.py:141-145`）；回报上限 `return_ceiling`（`engine.py:149`）；买入上限取 DCF 安全边际上限与回报上限的较小值（`engine.py:156`）；桥接字段必须与基年现金/债务/投资一致（`engine.py:81-84`）。
- 缺口：没有“全口径归母 EPS×可比 PE（不再另加净现金）”与“经营业务价值+净非经营资产−其他索取权”两个互斥模式；当前模型同时输出 DCF 权益桥（加回 investments、扣 debt/minority）和基于含 `investment_income` 的 EPS×exit_pe 的退出价，二者口径混用；`model-contract.md:11` 只能口头上要求“comparable treatment of excess cash and investment income”，代码未强制；没有按桥接逐项归属的防重复校验，也没有“现金利息已资本化不再重复加回”的测试。
- 结论：P2-03 需实现显式估值模式选择、口径一致性校验与测试；并同步明确 `exit_pe` 路径下非经营资产/债务是否已反映。

### F-04 动态回购与股数 — **部分实现**

- 已有：每年 `buyback`（现金额）与 `buyback_price` 为显式情景输入（`engine.py:88-90`）；股数递减 `shares = prev.shares − buyback / buyback_price`（`engine.py:110`）；要求 `shares > 0`、`buyback >= 0`、`buyback_price > 0`（`engine.py:95,119`）；现金下限约束回购后现金（`engine.py:120`）；EPS = 归母利润 / 期末股数（`engine.py:124`），`model-contract.md:5` 注明期末口径、历史加权平均口径。
- 缺口：回购金额不受“可用现金与政策约束”派生，只靠 cash floor 事后报错；回购价格没有与估值倍数/EPS 挂钩的路径（每年可手填常数，缺少“高价格→少注销股”的同金额比较机制/测试）；未区分年内加权平均股数与期末股数、库存股/注销时点；无股票发行/稀释路径（文档声明不支持）。
- 结论：P2-03 按 F-04 增加动态回购政策、价格路径假设与加权/期末股数区分测试。

### F-05 营运资本分类 — **部分实现（分类与敏感性未实现）**

- 已有：预测 NWC = revenue × `nwc_ratio`（原 `scripts/engine.py:102`，P0-02 后位于 `src/vip/engine.py`），FCFF 使用绝对变化 `delta_nwc = nwc − previous.nwc`，再以 `FCFF = NOPAT + D&A − capex − delta_nwc` 扣减（原 `engine.py:103-104`）：负 NWC 变得更负（如 −10→−12）时 `delta_nwc = −2`，`−delta_nwc = +2`，在 FCFF 中形成现金流入；负 NWC 反转/向零回升（如 −10→−5）时 `delta_nwc = +5`，形成现金流出。原 P0-01 文本将方向写成“向更负变化……流出”，方向有误；按独立审查意见在 P0-02 更正（见文末更正记录）。基年平衡恒等式包含 NWC（`engine.py:77-79`）；`audit.py:20` 的 legacy 审计会标记“net operating working capital negative; test unwind”。
- 缺口：没有版本化经营性/融资性/非经营科目映射，无法把预计负债、递延收益、递延税项等按依据分类并做敏感性；`nwc_ratio` 仍是简单收入比例，不区分负 NWC 的反转情景与绝对额路径；负 NWC 警示只在 legacy `audit.py`（`run.py`/V3 输出不使用），V3 `evaluate` warnings 不含该项；无负 NWC 反转专项测试。
- 结论：P2-02 需建立分类映射版本、披露与敏感性，并把负 NWC 反转警示接入 V3 输出。

### F-06 终值 — **部分实现**

- 已有：要求 `incremental_roic > 0` 且 `0 <= growth < incremental_roic`（`engine.py:131-135`）；终值 FCFF = 次年正常化 NOPAT × `(1 − g/ROIC)`（`engine.py:136-137`）；`dcf` 要求 `g < wacc`（`engine.py:40`）；结果含 `terminal_share_ev`（`engine.py:49`）；`evaluate` 输出 `sensitivity`（WACC×g 网格，条件 `0 <= g < min(w, roic)`，`analytics.py:30-37`）；测试 `test_terminal_reinvestment`、`test_wacc`、`test_catl_regression`（后者验证旧终值外推口径兼容）。
- 缺口：V3 `run.py`/`evaluate` 未把 `terminal_share_ev > 60%` 或其他终值占比警示写入输出（该 flag 仅在 legacy `audit.py:20` 且仅 `legacy_run.py` 使用）；没有检查终值经济状态（终值利润率、资本强度、增长）与显性期第 10 年是否收敛；没有终值占比/参数敏感性披露测试；没有拒绝无依据高增长的规则（当前只要求用户填 `incremental_roic`）。
- 结论：P2-03 需补充终值占比与收敛披露、warning 进入 V3 输出及回归测试。

### F-07 风险与流动性 — **部分实现**

- 已有：四情景含显式 `stress`（`pipeline.py:59,81-85`，压力估值不得高于基准）；现金下限违反直接抛错阻断（`engine.py:120`，CLI 捕获为 DEFER/错误）；`risk()` 要求用户确认 `user_confirmed:true` 与 `weight/loss_budget/stress_decline` 否则 UNKNOWN（`engine.py:161-164`）；`decide` 在风险 UNKNOWN 时阻断买入（`engine.py:175,177`），超限且持有时 `REDUCE_REVIEW`（`engine.py:173）；测试 `test_unknown_budget`、`test_unconfirmed_budget`、`test_over_budget`、`test_buy`、`test_size`、`test_stress`。
- 缺口：压力情景只是普通十年 DCF 驱动参数（经营恶化/营运资本/融资约束/现金储备需用户自行写入输入，无专门的压力模型模板或约束）；无融资/困境模型，现金不足仅报错；组合风险只有单资产 `weight × decline` 工具（`analytics.py:26-28`），未涵盖持仓关联、杠杆、流动性；`stress_loss` 是压力内在价值相对价格跌幅代理（`pipeline.py:94-96`），不是最大可能损失；未知预算阻断新增但不推断超限，符合原则，但缺政策有效期/版本记录。
- 结论：P2-03/P4-02 需补充压力情景显式经营假设、融资约束与风险政策持久化/审计；保持未知不判超限。

### F-08 时点及桥接 — **基本已实现（有保留）**

- 已有：`forecast` 校验预测年恰为 `base_year+1..+10`（`engine.py:71`，基准年整年 FCFF 不进入预测期）；`dcf` 要求恰好十个未来年且从 `valuation_year+1` 开始（`engine.py:39-41`，测试 `test_base_year`、`test_catl_regression` 的基准年注入应报错）；`valuation_date` 必须是 `base_year-12-31`（`engine.py:66-67`）；`pipeline.compute` 强制 `valuation_date_basis` 为 `year_end_actual`（cutoff=actual_period=valuation_date）或 `year_end_approximation`（0≤gap≤31 天）（`pipeline.py:60-67`），且 `year_end_actual` 时校验 revenue/shares/equity 与模型基年一致；桥接一次处理现金、受限现金、经营现金、投资、债务、少数股东与其他索取权（`engine.py:43-46`），并检查桥接现金/债务/投资等于基年、少数股东未遗漏（`engine.py:80-84`）；测试 `test_dates`、`test_opening_balance`、`test_minority`、`test_bridge_mismatch`、`test_cash_overlap`、`test_price_binding`。
- 保留/缺口：仅支持年末或 ≤31 天近似，精确估值日期不支持（文档已明确）；退出 PE 一侧的桥接口径不一致属于 F-03；桥接项仅做现金流/估值层一次性处理，尚未与 F-01/F-02 的动态投资资产、受限现金滚动统一。

**F 专项汇总**

| 专项 | 现状 | 主要缺口 / 后续任务 |
|---|---|---|
| F-01 非经营收益现金化 | 未实现 | 全量视为现金收入；需分类、投资资产滚动、现金化测试（P2-02） |
| F-02 动态经营现金 | 部分实现 | 只有固定桥接扣除与统一现金下限；需动态储备/受限现金滚动（P2-02） |
| F-03 退出估值口径 | 部分实现 | 无互斥估值模式与口径一致性校验（P2-03） |
| F-04 动态回购与股数 | 部分实现 | 无现金/政策驱动回购、价格路径、加权股数（P2-03） |
| F-05 营运资本分类 | 部分实现 | 无科目分类映射/版本/敏感性，负 NWC 警示未接入 V3（P2-02） |
| F-06 终值 | 部分实现 | 有 g/ROIC 约束和敏感性，缺终值占比告警/收敛检查（P2-03） |
| F-07 风险与流动性 | 部分实现 | 风险门与现金下限已有，缺显式压力/融资约束与政策持久化（P2-03/P4-02） |
| F-08 时点及桥接 | 基本已实现 | 年末/≤31 天约定与桥接校验有测试；精确日期与 F-03 口径待补 |

## 10. 与历史材料（10-BASELINE.md）的差异与更正

- 历史材料记录旧 V3 为 29 工具、98 项离线测试、联网 DNS 失败；当前实际：工具仍 29，测试 114（113 pass+1 skip），联网部分路由已可访问但 `eastmoney_price` 本轮失败。
- 历史材料提到 `build_case.py` 存在于 V2.1 ZIP；当前仓库的 `scripts/build_case.py` 是本次 Claude Code 修复新增的 V3 版本，**V2.1 原始 ZIP 与 V2.1 `review/review_notes.md`/`test-log.txt` 不在当前仓库**，无法在本机核对原始 V2.1 研究产物；当前只有 `tests/catl_v2_regression.json`（bear/base/bull/stress 的 flows/discount/terminal_growth/net_claims/shares，回归期望值 148.65/377.89/609.69/97.32）与合成夹具 `examples/synthetic_case.json`。
- 历史材料指出的 V2.1 问题（退出 PE 口径、十倍单位、经营现金固定、NWC 分类、investment_income 混淆、基准年现金流误入）中：**基准年整年现金流误入已由 `dcf`/`forecast` 年份校验修复并有测试**；**十倍单位问题已有显式单位换算与测试**（`validate.reconcile`、`localfacts`/`providers` 显式单位，不一致抛错）；其余四项（F-01/F-02/F-03/F-04/F-05/F-06/F-07）在当前代码中 **仍然存在或仅部分缓解**（见第 9 节）。
- 历史旧 store.py 记录 4 表（raw/facts/filings/runs）；当前实际为 5 表（`reviews` 懒创建，首次调用 review 相关函数才出现）。迁移盘点必须以当前 schema 为准。

## 11. 后续任务调整建议（依据）

1. **P0-02 可安装包/统一入口/配置/日志**：当前无 `pyproject.toml`/`src/vip/`，脚本依赖 `sys.path` 与 `python` 命令（本机没有 `python`）。建议先做包骨架与 `vip` console script，同时保留 `scripts/vip.py`、`run.py`、`mcp_server.py` 作为薄包装，以免破坏 114 项测试和 Skill 文档命令；把 `VIP_DB`、`--db`、MCP 环境变量语义写进配置模块并测试 CLI/MCP 同参数同结果（当前已共用 `tools.invoke`，但 MCP 无 `--db`）。
2. **P1-01 真实数据源验收**：当前 `cninfo`/`eastmoney_income` PASS、`eastmoney_price` FAIL（`push2his` 远端断连，重复一致），且 `doctor` 退出码 0 掩盖单点失败。建议 P1-01 范围先聚焦已有三个适配器的错误分类、重试/超时/代理设置、逐项状态与退出码、三家非金融公司样本；不要先加新数据源。`eastmoney_price` 需要记录具体请求与响应并判断是端点变更、限流还是需要 UA/参数调整；`Tushare` 无 token 只能标未验证。
3. **P0-03 迁移/备份**：当前 `user_version=0` 且无迁移/备份；建议先建立 `migrations/` 版本号（不直接 `CREATE TABLE IF NOT EXISTS` 覆盖旧库）、SQLite online backup 脚本、临时库升级/回滚测试、旧库副本只读验收；在迁移说明中固定 `raw/facts/runs/reviews` 的哈希身份公式，明确不可随意改解析器导致既有 review/run 失效。不要在本阶段或 P0-03 对默认路径现有 663552 字节文件直接操作，先由负责人决定保留或删除。
4. **P2-01 历史回归 fixtures**：当前只有 `catl_v2_regression.json` 和合成 `synthetic_case.json`；10-BASELINE 提到的 V2.1 ZIP、历史 `review_notes.md`/`test-log.txt` 不在仓库内。建议先固化现有 V2.0 回归（4 情景目标值、原始输入/输出来源与哈希）并补齐 V2.1 输入夹具；若负责人无法提供历史 ZIP，P2-01 需缩小为“现有可用夹具 + 明确缺失清单”，不要让 P2-02/P2-03 因等待历史资料阻塞。
5. **P2-02/P2-03/P2-04**：与第 9 节一一对应，优先级建议 P2-02 先做 F-01/F-02/F-05（直接影响 FCFF/现金口径），再做 P2-03 的 F-03/F-04/F-06/F-07 与 F-08 精确日期（若需要）；每项先写失败回归测试（注入“无现金权益法收益”“收入翻倍动态运营现金”“现金利息已资本化不重复加回”“高回购价少注销股”“负 NWC 绝对额反转”“终值占比”等）再改模型。P2-04 需把独立重建审计扩展为跨模型/多缺陷注入，并明确当前 `independent.py` 与主模型共用假设的局限。
6. **P3-01/P3-02**：当前 `evaluate` 是同步一次函数、无阶段/断点恢复、无报告渲染/manifest；建议新状态机先复用现有 `runs` 表并设计向后兼容扩展（新表/新字段需迁移框架），不要破坏现有 `run.py` 输出键。报告渲染以当前 `evaluate` 冻结结果为数据源，金额单位/舍入由程序生成。
7. **P4-01/P4-02/P5**：当前 `screen_stocks`、`compare_opportunities`、`backtest` 已有最小实现，但受限于本地存档与显式外部数据；P4-01 先补覆盖率/候选归档与缺失统计，P4-02 补风险政策/持仓持久化与用户确认审计，P5-01 需真实历史时点数据，当前无法启动（无历史成分/退市/复权库）；不要用现有 `screen_stocks` 或 `backtest` 冒充全市场/历史业绩。
8. **新增 backlog 小项（非本阶段修改）**：`tests/test_v3.py:105-106` 的 Python 3.14 `SyntaxWarning`（非法转义字符串）应在后续测试维护中修正；`doctor` 端到端退出码语义（单端点失败仍为 0）建议在 P1-01 明确；`doctor --online` 在默认路径写库的副作用不适合作为默认自检，建议 P0-02/P1-01 把自检默认改为临时或显式 `--db`；`references/evidence-and-schema.md` 已在 README 标注 legacy，后续可保持不参与 V3。

## 12. 无法确认/阻塞项

- V2.1 历史 ZIP、`review_notes.md`、`test-log.txt` 不在仓库/当前环境，无法核对 10-BASELINE 中的原始历史结论，只能引用当前 `catl_v2_regression.json` 回归测试。
- 默认路径 `~/.value-investing-pro/research.sqlite3` 未打开检查内部行数/内容（本阶段禁止触碰真实库；仅确认存在与大小），其使用者/来源需负责人确认。
- `TUSHARE_TOKEN` 未提供，Tushare 真实接口与权限未验证。
- 当前环境无 `pypdf` 与 `python` 命令；PDF 抽取测试跳过，文档中的 `python ...` 命令需宿主环境确认。
- 真实网络端点会变化：本轮 `eastmoney_price` 失败而 `cninfo`/`eastmoney_income` 成功，无法在当前环境判断是否长期阻断；P1-01 需进一步实测。
- 当前无 CLAUDE.md；未发现现有规范需要合并覆盖（详见第 13 节）。

## 13. CLAUDE.md 合并建议（不直接创建/覆盖）

仓库当前无根目录或子目录 `CLAUDE.md`，也无 `.claude/` 配置。建议（供负责人确认后由后续任务创建，非 P0-01 文件变更）：

- 新建根目录 `CLAUDE.md`，仅保留简短入口规则并引用 `docs/v4/08-AGENT-RULES.md`，不要复制全部设计文档；
- 明确每次会话顺序：读 `docs/v4/00-START-HERE.md`、`01-VISION.md`、`06-BACKLOG.md`、`09-STATUS-AND-ADR.md` 与本任务相关文档；
- 保留规范要点：先读取当前代码与 Git 状态、先测试后修改、保留 dev 已有修复、当前任务外发现写入 backlog、不删除原数据/不提交私密数据、不自动交易、不绕过访问限制、未经许可不 push/force/reset、重大变更登记 ADR；
- 说明当前仓库为 V3.0.0 基线（`scripts/` 平铺 + Skill 同目录），V4 目标为 `src/vip/` 独立包 + 薄 Skill，Phase 0 阶段按 `06-BACKLOG.md` 顺序推进；
- 如负责人已有本地 CLAUDE.md，应保留其个人/团队规则，只追加引用与冲突说明，不覆盖。


## 更正记录

- 更正日期：2026-12-19（P0-02 期间）。
- 位置：第 9 节 F-05 营运资本分类。
- 原文误述：“负 NWC 向更负变化时确实按绝对额流出处理”，方向错误。实际代码 `FCFF = NOPAT + D&A − capex − delta_nwc`：负 NWC 变得更负（−10→−12）时 `delta_nwc = −2`，`−delta_nwc = +2`，是现金流入；负 NWC 反转/回升（−10→−5）时 `delta_nwc = +5`，产生现金流出（供应商融资回吐/支付）。该公式本身按绝对变化额计算，未把比率变化误当作现金释放。
- 历史记录保留：P0-01 阶段报告（`docs/v4/status/P0-01.md`）与 P0-01 提交（`a25d281`）作为当时盘点记录保持原样，未改写历史；本文件仅就地更正此段并在此登记更正说明。
