# ADR-007：SQLite Schema 版本、事务化迁移与可验证备份恢复策略

- 编号：ADR-007
- 日期：2026-12-20
- 状态：Accepted（P0-03 任务范围；P1 补修按本 ADR 既有迁移框架追加 schema v2；P3-01 追加 schema v3 工作流/阶段/产物表）
- 批准者：用户（P0-03 开发任务说明）

## 背景
P0-01/P0-02 后数据库仍为未版本化 V3 schema（`PRAGMA user_version=0`）：`raw`、`facts`、`filings`、`runs` 四表由 `CREATE TABLE IF NOT EXISTS` 初始化，`reviews` 懒创建；没有 schema 版本、迁移、备份/恢复或未知 schema 拒绝机制。P0-03 需要在保留现有数据、哈希身份和业务计算完全兼容的前提下建立安全的数据库生命周期基础，且不提前实施 Phase 1 业务表。

## 选项
1. 继续仅用 `CREATE TABLE IF NOT EXISTS` 自动补表（简单但会掩盖不兼容、无法处理版本差异，已明确禁止）。
2. 直接重写全部目标 V4 业务表并一次性迁移（范围过大，违反增量迁移）。
3. 保留现有 v3 持久化实现，引入 `PRAGMA user_version` 显式版本识别、最小 v1 schema（保证 `reviews` 表与 `fact_lookup` 索引）、有序事务化迁移、SQLite 在线备份与校验恢复、以及只读检查工具。

## 决策
采用选项 3：

- Schema 版本：当前 `CURRENT_SCHEMA_VERSION=3`，已知旧库为 `2`/`1`/`0`。状态区分 `blank` / `legacy_v0` / `legacy_v1` / `legacy_v2` / `current_v3` / `unknown` / `future`。P3-01 追加 v3 表（`workflows`、`workflow_stages` 追加式尝试记录、`artifacts` 内容寻址产物），旧表与哈希语义不变。P1 补修新增 v2 表以区分首次/最近获取时间、持久化正式研究快照及精确事实 ID、绑定 run 与快照，旧记录哈希/身份公式不变。
- 兼容规则：新空白库初始化 v3；已知 legacy v0/v1/v2 保持读写兼容且**不自动迁移**（旧库研究可用，持久化快照仅在 v2 启用，持久化工作流需 v3）；`unknown` 或 `future` schema 在 `Store` 打开与 `vip db migrate` 中一律拒绝且不修改文件；不再用 `CREATE TABLE IF NOT EXISTS` 掩盖结构不兼容。
- 迁移：有序注册（`0 -> 1` 补齐 `reviews`/`fact_lookup`；`1 -> 2` 新增 `raw_observations`/`snapshots`/`snapshot_facts`/`run_snapshots`；`2 -> 3` 新增 `workflows`/`workflow_stages`/`artifacts`；最终写入 `user_version=3`），单事务执行、提交前验证、失败回滚、重复运行无操作；真实迁移前自动创建并验证备份。
- 备份：使用 SQLite 在线备份 API（非文件复制），生成 JSON manifest（schema 版本、软件包版本、创建时间、大小、SHA-256、完整性结果、表行数），拒绝覆盖既有文件。
- 恢复：校验 manifest、哈希、大小、完整性及版本兼容性，只写入新路径，禁止覆盖当前数据库。
- 接口：`vip db status|check|backup|migrate [--dry-run]|restore`，只读查询/检查/dry-run 不修改被检查库；不暴露给 MCP；研究 Agent 不得自行执行破坏性数据库操作。
- 版本语义保持区分：软件包版本、API 版本、模型版本、MCP 协议版本、数据库 Schema 版本互不强制相等（见 README “Version semantics”）。

## 理由与代价
- 理由：最小增量改动，复用 `src/vip/v3/store.py` 持久化能力，保留既有 raw/facts/runs/reviews 内容与哈希身份；防止未知/高版本库被静默破坏；可回滚、可验证。
- 代价：legacy v0/v1/v2 需要用户显式运行迁移才获得当前 v3 保证；新增少量维护代码与测试；备份会产生额外磁盘占用；迁移链目前为 `0->1->2->3` / `1->2->3` / `2->3`，旧库首次获取时间只能推断并带 `first_retrieved_quality` 标记；后续仍逐版本新增迁移并遵循同一框架。

## 影响
- 新库含 v2 四表与 v3 三表，`user_version=3`；旧 v0/v1/v2 库在显式迁移前保持原版本且可读写/研究；`vip doctor`/MCP/42 工具接口兼容；`db restore` 接受 legacy_v0/legacy_v1/legacy_v2/current_v3。
- 用户数据默认路径、配置优先级与 `VIP_DB` 兼容不变；数据库管理 CLI 不进入 MCP。

## 迁移和回滚
- 迁移：`vip db backup`（或 `db migrate` 自动备份）→ `vip db migrate --dry-run` → `vip db migrate` → `vip db check`。先在副本与临时目录演练，不直接对真实用户库执行。
- 回滚：迁移失败事务自动回滚；迁移后需要回退时，用迁移前备份 `vip db restore BACKUP --out NEW_PATH` 恢复到新路径并人工确认切换，不覆盖现有正式库。

## 相关文档
- `docs/v4/DB-MIGRATION.md`、`docs/v4/03-DATA.md`、`docs/v4/status/P0-03.md`、`docs/v4/09-STATUS-AND-ADR.md`
