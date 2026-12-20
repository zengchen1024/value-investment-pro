# SQLite 数据库生命周期、迁移与备份恢复指南

适用版本：Value Investing Pro `4.0.0.dev0`（P0-03 基线，含 P1 补修 Schema v2 与 P3 Schema v3）。相关代码：`src/vip/schema.py`、`src/vip/database.py`、`src/vip/v3/store.py`；CLI：`src/vip/cli.py`（`vip db ...`）。

## 1. Schema 状态与兼容规则

Schema 版本使用 SQLite `PRAGMA user_version`：

| 状态 | 判定条件 | 支持 | 处理规则 |
|---|---|---|---|
| `blank` | 文件存在且为 0 字节，或无用户表且 `user_version=0` 的空 SQLite 库 | 是 | `Store()` 首次打开时初始化为当前 v3；`vip db migrate` 可显式初始化；`status`/`check`/`migrate --dry-run` 不修改（路径不存在为 `missing`，不自动创建） |
| `legacy_v0` | `user_version=0`，存在且仅存在已知五表 `raw/facts/filings/runs`（可选 `reviews`），列定义完全匹配 | 是（读写兼容） | 可继续读写/研究，不自动迁移；`vip db migrate` 显式经 `0 -> 1 -> 2 -> 3` 升级 |
| `legacy_v1` | `user_version=1`，表集合为五表 + `fact_lookup`，列定义完全匹配 | 是（读写兼容） | 可继续读写/研究，不自动迁移；`vip db check` 给迁移警告；`vip db migrate` 显式 `1 -> 2 -> 3` |
| `legacy_v2` | `user_version=2`，五表 + `raw_observations`/`snapshots`/`snapshot_facts`/`run_snapshots`，列/外键/索引/DDL 完全匹配 | 是（读写兼容） | 可继续读写/研究，不自动迁移；workflow 持久化会明确要求迁移；`vip db migrate` 显式 `2 -> 3` |
| `current_v3` | `user_version=3`，v2 四表 + `workflows`/`workflow_stages`/`artifacts`，列/外键/索引/DDL 完全匹配 | 是 | 当前版本；新库由此版本创建；重复 migrate 为无操作 |
| `unknown` | `user_version` 非 0/1/2/3；或表集合/列定义不符合已知 schema；或文件损坏/不可读 | 否 | 拒绝写入/迁移（`SchemaRefusedError` / `Store` 抛错），文件不修改；`vip db status/check` 只读报告问题 |
| `future` | `user_version > 当前支持版本`（当前为 3） | 否 | 拒绝写入/迁移，提示升级软件；文件不修改 |

当前 schema 版本常量：`src/vip/schema.py` 的 `CURRENT_SCHEMA_VERSION = 3`（`LEGACY_SCHEMA_VERSION = 0`）。`Store` 打开数据库时先只读校验 schema，不再用 `CREATE TABLE IF NOT EXISTS` 掩盖结构不兼容；仅对确认的空白库创建 v3 schema。未知或更高版本数据库不会被自动覆盖。

v1→v2 新增表：`raw_observations`（`first_retrieved`、`last_retrieved`、`first_retrieved_quality`）、`snapshots`（持久化正式研究快照 body/digest）、`snapshot_facts`（精确 fact_id 列表与 metric/period/scope/unit/value）、`run_snapshots`（run_id→snapshot_id 绑定）。迁移 v0/v1 时，旧库只有最后获取时间 `retrieved`；`first_retrieved` 回填为同一时间并标记 `first_retrieved_quality='inferred_from_last_retrieved'`（新 v2 保存为 `exact`），不伪称历史首次时间可知。五表原字段与哈希/身份公式保持不变。

v2→v3 新增表：`workflows`（workflow_id、唯一 idempotency_key、symbol/cutoff、request_digest、status、带 digest 的 body）、`workflow_stages`（追加式阶段尝试记录：stage、attempt、status、input_digest、输入/输出 artifact IDs、JSON 日志、error、起止时间）、`artifacts`（内容寻址产物：id 由 media_type+sha256 计算、body/sha256 校验）。迁移只新增表，不修改既有表/数据；失败事务回滚并保留 v2 与迁移前备份。

## 2. 备份（SQLite 在线备份 API）

`vip db backup` 使用 SQLite `Connection.backup()` 在线备份 API 从一个只读连接复制一致性快照，**不是**简单复制正在写入的数据库文件。备份同时生成 manifest 文件 `<backup_file>.manifest.json`（拒绝覆盖已有备份或 manifest）。

```bash
vip --db /path/research.sqlite3 db backup --out /path/backups/research-20261220.sqlite
# 也可使用 --db 放在 db 之后，或通过 VIP_DB/配置文件/默认路径解析：
vip db backup --db /path/research.sqlite3 --out /path/backups/research-20261220.sqlite
```

Manifest 字段：

| 字段 | 含义 |
|---|---|
| `manifest_version` | manifest 结构版本（当前 1） |
| `backup_format` | `sqlite3-backup-api` |
| `created_at` | UTC ISO 时间 |
| `package_version` / `api_version` / `model_version` | 软件包 / API / 财务模型版本 |
| `schema_version` | 备份数据库的 `PRAGMA user_version`（v3=3，v2=2，v1=1，legacy=0） |
| `schema_state` | 备份数据库分类（`legacy_v0` / `legacy_v1` / `legacy_v2` / `current_v3` / `blank` 等） |
| `source_state` / `source_user_version` | 源数据库分类与版本 |
| `source_file` / `backup_file` | 源/备份路径（本地运行记录；不提交仓库） |
| `size_bytes` | 备份文件字节数 |
| `sha256` | 备份文件 SHA-256 |
| `integrity_check` | 备份数据库 `PRAGMA integrity_check` 结果（必须为 `ok`） |
| `table_counts` | 各表行数（仅现有表；空白/无表为空） |

## 3. 迁移（版本化、事务化、先备份）

```bash
# 1) 只读查看状态/迁移计划（不修改数据库）
vip --db /path/research.sqlite3 db status
vip --db /path/research.sqlite3 db check
vip --db /path/research.sqlite3 db migrate --dry-run

# 2) 真实迁移：legacy v0/v1/v2 -> v3 前自动创建并验证备份（可选 --backup-out 指定路径）
vip --db /path/research.sqlite3 db migrate
vip --db /path/research.sqlite3 db migrate --backup-out /path/backups/pre-migrate.sqlite

# 3) 验证
vip --db /path/research.sqlite3 db status
vip --db /path/research.sqlite3 db check
```

- 迁移步骤由 `src/vip/database.py` 的 `MIGRATIONS` 有序注册（当前 `0 -> 1: v1_baseline_schema` 补 `reviews`/`fact_lookup`；`1 -> 2: v2_observation_times_and_persisted_snapshots` 建四张新表并回填 `raw_observations` 时间与 inferred 质量标记；`2 -> 3: v3_workflows_stages_and_artifacts` 建 workflow 三表；最终写入 `user_version=3`）。未注册的版本路径会拒绝；不允许跳步/降低版本。
- 真实迁移前**必须**先有可验证备份：`db migrate` 在 legacy 库上自动使用在线备份 API 创建备份并验证完整性/SHA-256；备份失败则不进行任何迁移。自定义 `--backup-out` 路径必须不存在。
- 迁移在单个 `BEGIN IMMEDIATE` 事务中执行，事务内应用全部迁移步骤、设置 `PRAGMA user_version` 并以只读分类校验迁移后 schema；任何异常都 `ROLLBACK`，保留旧库状态与数据；失败信息包含备份路径。
- 重复运行安全：已是 `current_v3` 时返回 `changed: false`、`migrations: []`，不写入数据库、不生成额外备份。
- 空白库（0 字节或空 SQLite 文件）`db migrate` 在事务中初始化 v3（无数据可备份，不需要备份）；`--dry-run` 只报告计划不写文件。
- 迁移完成后自动执行 `db check` 验证完整性、schema 与记录哈希；验证失败时报告错误及备份路径。
- **回滚方法**：迁移失败由事务自动回滚；迁移成功但业务验证需要回退时，使用迁移前备份恢复到**新路径**（见下节），确认后由人工切换数据路径，禁止直接覆盖当前数据库。

## 4. 恢复（校验后写入新路径）

```bash
vip db restore /path/backups/pre-migrate.sqlite --out /path/restored-research.sqlite
# 显式 manifest：--manifest /path/backups/pre-migrate.sqlite.manifest.json
```

- 校验顺序：manifest 存在且字段齐全 → 备份文件大小与 SHA-256 匹配 manifest → manifest `integrity_check=ok` → 只读打开备份运行 `PRAGMA integrity_check` → Schema 状态与版本兼容（仅接受 `legacy_v0`、`legacy_v1`、`legacy_v2` 或 `current_v3`，拒绝 `unknown`/`future`/`blank`）→ manifest 的 `schema_version`/`schema_state` 与备份库一致 → 目标路径不存在（**拒绝覆盖任何已有文件**，包括当前正式库）→ 复制到临时文件并再次验证 SHA-256、schema 与完整性 → 原子改名到目标路径。
- 失败时清理临时文件，不创建/不修改目标路径。恢复不修改原备份与 manifest。
- 恢复 legacy v0/v1/v2 备份得到同版本副本（版本兼容）；之后可对其运行 `vip db migrate` 按迁移链升级到当前 v3 并再次备份。

## 5. 完整性检查（`vip db check`，只读）

只读打开数据库执行：

1. Schema 分类与结构校验（未知/高版本直接失败并报告问题）；
2. `PRAGMA integrity_check`；
3. `PRAGMA foreign_key_check`；
4. 记录哈希/身份校验（与 `src/vip/v3/store.py` 持久化实现一致）：
   - `raw`：`sha256(body) == digest` 且 id 等于 `sha256(canonical([provider,kind,symbol,url,origin,digest]))`；
   - `facts`：id 等于 `sha256(canonical([raw_id, fact fields]))`；
   - `runs`：`sha256(body) == id` 且 body 为合法 JSON；
   - `reviews`：`sha256(body) == digest` 且 body 为合法 JSON；
   - `raw_observations`：非空时间、`first <= last`、`first_retrieved_quality` 合法且 `last_retrieved` 与 `raw.retrieved` 一致，每条 `raw` 均有观测记录；
   - `snapshots`：body JSON 对象、digest 匹配、snapshot_id 与内容重算一致、facts 结构合法；
   - `snapshot_facts`：与 snapshot body 及归档 `facts` 表逐项一致；
   - `run_snapshots`：run 与 snapshot 均存在；
   - `workflows`：body digest 匹配、JSON 合法且 workflow_id/header 与 body 一致；
   - `artifacts`：`sha256(body) == sha256` 且 id 等于 `sha256(canonical({media_type,sha256}))`；
   - `workflow_stages`：attempt >=1，input/output_artifacts/log 为合法 JSON 字符串列表；
5. 输出各表行数、校验计数、前 50 条不匹配详情（含总匹配错误数）、警告与错误列表。

合法 legacy v0/v1/v2 库检查通过但带“建议 migrate”警告；空白库检查通过并带提示。

## 6. CLI 约定与限制

- 所有 `vip db` 子命令的数据库路径遵循统一配置优先级：显式 `--db` > `VIP_DB` > 本地配置 `db_path` > 默认 `~/.value-investing-pro/research.sqlite3`；`--db`/`--config`/`--log-level` 可放在 `vip` 全局、`db` 组或叶子子命令（叶子 > 组 > 全局）。`--config`/`VIP_CONFIG` 同样适用。
- 退出码：`0` = 成功 / 当前版本 / 支持且检查通过；`1` = 不支持/拒绝/失败/检查失败；`2` = CLI/配置解析错误。`status`/`check` 不创建缺失数据库（返回 `MISSING`/`FAIL` 与退出码 1）。
- 数据库管理接口**不暴露给 MCP**（数据库管理命令不加入工具注册表），研究 Agent 不得自行执行迁移/恢复/破坏性操作；需人类明确授权与备份。
- 本阶段不做自动后台迁移、不迁移真实用户数据库、不修改既有五表字段或哈希语义；真实用户库需在其副本上演练后再迁移。Schema v2/v3 新表只通过迁移/新建库加入；P3-01 已在测试库副本完成 v2→v3 迁移、失败回滚、备份恢复与 check 演练；默认用户数据库未触碰。
