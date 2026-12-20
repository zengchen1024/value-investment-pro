# 阶段统一报告：P1（P1-01 / P1-02 / P1-03）与 P0 补修收尾

日期：2026-12-20
分支：`dev`
起始基线：`106865c`（P0 补修与加固提交）
P1 代码提交：`a7d0f3f`（P1-01）→ `532a414`（P1-02）→ `4f03a7e`（P1-03）
本统一报告/测试日志提交：见 `git log -1`（`dev` HEAD）
未 push；未进入 P2；未修改财务模型、估值/决策规则；未触碰真实用户数据库；未引入付费数据源。

## 1. 目标、执行闭环与结论

按用户授权连续完成已通过独立审查的 P0 主体补修后的 P0 加固收尾，以及整个 P1：
- 每项任务执行“实现 → 离线回归测试 → 独立子代理审查 → 修复 → Git 提交 → 更新报告/证据”。
- P1-01、P1-02、P1-03 分别独立提交；P0 加固与部分修改已包含在基线提交 `106865c` 中，本阶段未改写历史。
- 最终状态：**P1 完成（PASS）**，无阻塞项；按授权在 P1 结束后停止，不进入 P2。

## 2. 各任务完成情况与证据

### P0 补修/加固（基线 `106865c`，本阶段复核）
- 迁移与空库初始化的结构/外键/内容验证在事务 COMMIT 前执行，失败回滚；`schema.py` 强化外键定义、索引字段/顺序/排序规则/异常对象识别；新增故障注入/原子性回归测试。
- 复核结果：既有数据库生命周期测试保持通过；未改变 schema 版本（当前 `1`）。

### P1-01 真实数据源修复与三家非金融企业验收（提交 `a7d0f3f`）
- 保留 Eastmoney `push2his` 为行情主源并做 1 次进程内重试（捕获 `URLError`/`TimeoutError`/`OSError`/`HTTPException`，含 `RemoteDisconnected`）；失败时回退固定 HTTPS 主机 `web.ifzq.gtimg.cn` 的腾讯不复权日 K（`bfq`），结果显式返回 `sources`/`primary_source`/`fallback_used`/`fallback_errors`。
- 东方财富资产负债表改用详细报表 `RPT_F10_FINANCE_GBALANCE`（`SECUCODE` 过滤），映射 `SHARE_CAPITAL→shares`（shares_bn）与 `MINORITY_EQUITY→minority_equity`；legacy `RPT_DMSK_FN_BALANCE` 映射依据 URL 保留以复验旧归档。
- HTTP-200 但解析失败响应先解析校验再归档，不污染缓存；缓存解析失败视为未命中重新抓取；`collect_company` 在回退时标 `DEGRADED`/`PARTIAL` 并列 `network_anomalies`；`doctor` 在真实价格主源失败回退时判 `eastmoney_price` FAIL 且退出码 1。
- 真实联网证据：`P1-01-real-data-acceptance.json`（300750.SZ / 600519.SH / 000333.SZ；profile/三表/行情/公告/字段来源与缺失）、`P1-01-price-endpoint-investigation.json`（端请求参数、8 次直接探测 ERROR `RemoteDisconnected`、回退 raw_id/URL/digest/body 前缀与收盘事实）。本次验收中三家行情均来自披露的 Tencent 回退源；未伪造东财联网成功，东财主源成功路径由离线测试覆盖。
- 审查：独立子代理审查提出 10 项问题，已全部修复并增加回归测试；`tests/test_p1_providers.py` 13 项、`tests/test_doctor.py` 回退 FAIL 回归。

### P1-02 增量采集、原始归档、ETL、版本化事实与快照（提交 `532a414`）
- 归档复用覆盖 `financials`/`prices`/`filings`/`profile`/`market_universe`/`download_filing`，按 provider/kind/symbol/记录 URL 查找已校验 raw；`refresh=True` 强制重取；`Store.save` 相同 raw 身份时更新 `retrieved` 观测时间，使 A→B→A 刷新后缓存反映最新观测。
- `ArchiveIntegrityError` 显式传播 raw 哈希/身份篡改，价格主源/回退路径不会用备用源掩盖篡改；`download_filing` 支持 `refresh` 并校验 `%PDF-`；filings 返回 `served_from_archive`/`stock_list_cached`/`filing_index_cached`。
- `data.snapshot` 折叠跨 raw 的逻辑相同观测（保留最早归档规范事实），避免修改 cutoff/start 或重复下载导致重复事实/修订/旧快照 ID 改变；provider/冲突 ID 固定排序，冲突采用对称相对跨度判断；`snapshot_id` 覆盖所选事实、冲突与 `revisions`；revision 版本含 `selected`/`superseded`。
- 旧快照语义：更晚 `published` 日期的修订不改变旧 cutoff；若供应商回溯修订且保持/回填同一 `NOTICE_DATE`，旧 cutoff 重算呈显式同发布日冲突并拒绝选值（测试与文档如实说明），不声称无持久化 as-of 表时的字节级旧快照。
- 真实联网证据：`P1-02-acceptance.json`（300750.SZ；第一次 raw=3/facts=98，第二次三表全部 `served_from_archive=true` 且计数不变；filings 两次 30 条、raw=5 不变，第二次 `stock_list_cached=true`、`filing_index_cached=[true,true,true]`、`complete_pages=false` 记录页上限；`snapshot_repeatable=true`、`raw_hash_reverify_ok=true`、`database_check=PASS`）。
- 审查：独立子代理审查提出 10 项问题，已全部修复；`tests/test_p1_data.py` 15 项。

### P1-03 历史指标、语义核验与异常记录（提交 `4f03a7e`）
- `data.metrics`：期间取所有事实期间并集（仅资产负债表期间也输出 missing/checks/anomalies）；算术前校验规范单位与组件 scope/unit，不一致则省略值并记录异常（`metric_unit_mismatch`、`ambiguous_metric_scope`、`ttm_scope_or_unit_mismatch`、`quarter_scope_or_unit_mismatch`、`fcf_scope_or_unit_mismatch`、`balance_scope_mismatch`、`eps_scope_mismatch`）；`evidence_meta` 携带 scope/unit/published/provider。
- 严格容差：balance `abs(a-(l+e)) <= max(1e-6, 1e-9*max(|a|,|l|,|e|))`；EPS 相对 2% 容差且 EPS/归母净利润同 scope；`CORE_METRICS` 纳入 shares/minority_equity/eps_basis_shares 等，缺失只列 `missing` 不补零；四类业务异常 `balance_sheet_mismatch`/`revenue_nonpositive`/`negative_equity`/`eps_income_inconsistent` 均有独立测试与证据 ID；顶层 `formula_version='vip-metrics-1'`/`mapping_version`/`semantic_review`/`anomaly_count`。
- PDF 核验：`suggest_primary_claims` 仅输出绑定已归档 snapshot fact 的候选（含 `numeric_index`/`expected_value`/`extracted_value`/`vendor_fact_id`/`expected_value_source`）；无 vendor fact 不产生 PDF 自证候选；EPS 列语义（单季 vs 年初至今）未核验前不自动匹配并列入 `manual_review`；`minority_equity` 纳入主行扫描；`verify_claim` 对可选 `vendor_fact_id` 校验事实/期间/scope/expected_value 绑定，结果仍为 `semantic_status='UNKNOWN'`。
- 真实联网证据：`P1-03-real-data-acceptance.json`（venv pypdf 7.4.2；三家指标完整 `values`/`evidence_meta`/`evidence_ids`；balance PASS、anomalies=[]、`metrics_repeatable=true`/`snapshot_repeatable=true`、`missing_not_zero=true`、缺失 `['eps','eps_basis_shares']`；vendor-backed PDF `NUMERIC_MATCH` 7/5/7，全部 `expected_value_source='archived_fact'`、`semantic_status='UNKNOWN'`；EPS 明确 UNKNOWN/manual_review；suggestion_missing 如实列出未匹配项）。
- 审查：独立子代理审查提出 9 项问题，已全部修复；`tests/test_p1_metrics.py` 12 项。

## 3. 实际测试日志（已实际运行，非模拟替代联网验收）

命令与环境（离线单测均在临时 DB/夹具中运行，不访问网络；联网验收证据单独保存在上列 JSON）：

1. 系统 Python 3.14.4（无 pypdf，1 项可选 PDF 测试按设计 skip）：
   `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`
   退出码 0；Ran 214 tests；OK (skipped=1)；0 failures/errors。
   日志：`docs/v4/status/P1-test-log-system-no-pypdf.txt`
2. 隔离 venv `/tmp/p002_final_venv`（Python 3.14.4 + pypdf 7.4.2，包含真实 PDF 解析测试）：
   `PYTHONDONTWRITEBYTECODE=1 /tmp/p002_final_venv/bin/python -m unittest discover -s tests -v`
   退出码 0；Ran 214 tests；OK；0 failures/errors/skipped。
   日志：`docs/v4/status/P1-test-log-venv-pypdf.txt`
3. P1 新增/更新的离线测试：`tests/test_p1_providers.py` 13 项、`tests/test_p1_data.py` 15 项、`tests/test_p1_metrics.py` 12 项、`tests/test_doctor.py` 回退降级回归；全部已有测试保留。
4. 真实联网验收（独立于离线测试，均在临时 SQLite 中完成并删除，无密钥/付费源）：
   - P1-01 三家采集/接口调查：`P1-01-real-data-acceptance.json`、`P1-01-price-endpoint-investigation.json`
   - P1-02 增量复用：`P1-02-acceptance.json`（`database_check=PASS`）
   - P1-03 历史指标与 PDF 匹配：`P1-03-real-data-acceptance.json`

## 4. Git 变更摘要（`106865c..4f03a7e`；本报告/日志为随后文档提交）

提交：
- `a7d0f3f` fix(v4): P1-01 price endpoint fallback and real-data acceptance — 8 files, +1653/-34
- `532a414` feat(v4): P1-02 incremental archive, deterministic snapshots and revisions — 6 files, +665/-21
- `4f03a7e` feat(v4): P1-03 historical metrics, claim binding and anomaly records — 10 files, +2848/-43

累计 diff stat（21 files changed, 5162 insertions(+), 94 deletions(-)）：
```
CHANGELOG.md                                       |    9 +
README.md                                          |    5 +-
docs/v4/09-STATUS-AND-ADR.md                       |   15 +-
docs/v4/status/P1-01-price-endpoint-investigation.json | 153 ++
docs/v4/status/P1-01-real-data-acceptance.json      | 1057 +++++++
docs/v4/status/P1-01.md                             |   87 ++
docs/v4/status/P1-02-acceptance.json                |  160 ++
docs/v4/status/P1-02.md                             |   85 ++
docs/v4/status/P1-03-real-data-acceptance.json      | 2316 ++++++++++++++++++
docs/v4/status/P1-03.md                             |   84 ++
skills/value-investing-pro/references/v3-data-pipeline.md | 13 +-
src/vip/doctor.py                                   |    8 +-
src/vip/v3/data.py                                  |  210 +-
src/vip/v3/primary.py                               |   32 +-
src/vip/v3/providers.py                             |  142 +-
src/vip/v3/store.py                                 |   12 +-
src/vip/v3/tools.py                                 |   41 +-
tests/test_doctor.py                                |   14 +
tests/test_p1_data.py                               |  343 +++
tests/test_p1_metrics.py                            |  254 +++
tests/test_p1_providers.py                          |  216 +++
```
另有本统一报告与两份实际测试日志的最终文档提交；源码 ZIP 由该最终提交的 HEAD 使用 `git archive` 生成（不包含被 `.gitignore` 忽略的本地数据库/密钥/ZIP 自身）。

## 5. 数据安全、迁移与合规核查

- 未打开/修改/迁移/备份真实用户数据库：默认路径既有 `research.sqlite3` 在全部 P1 工作前后大小与 mtime 保持不变（663552 bytes，2026-12-19 21:59:09 +0800）；未执行 schema 变更/迁移；测试与联网验收仅使用自动删除的临时 SQLite。
- 未提交密钥、令牌、个人路径或真实持仓；已扫描新增文档/日志无 `/home/`、`/tmp/` 或个人用户名路径；联网证据仅含公开股票代码/公开接口返回与请求参数（公开固定 endpoint）。
- 未修改财务模型、估值/决策规则或投资方法；未引入付费服务/绕过访问限制；未自动交易；未 push/force push/reset；未进入 P2；未删除任何既有测试或原始数据文件。

## 6. 已知限制与风险（不虚假确定性）

- Eastmoney `push2his` 在本环境仍间歇性 `RemoteDisconnected`；真实行情验收可能使用并披露 Tencent 不复权 K 线回退，来源/错误/raw 摘要均记录；两者均非总回报且供应商 vintage 未认证。
- 快照未新增持久化 `snapshots` 表；更晚披露日期的修订保持旧 cutoff 不变，同发布日/回填日期修订以显式冲突呈现并拒绝选值，未提供 as-of 持久化快照，不证明供应商 vintage。
- 三家真实样本 `eps`/`eps_basis_shares` 缺失且 EPS 自动 PDF 匹配保守禁用，`eps_consistency` 为 UNKNOWN；PDF 数字匹配仅证明与归档 vendor fact 的数值一致（semantic_status=UNKNOWN），不证明会计列/期间/scope/附注语义；PDF 文本提取不支持扫描件/折行。
- 公告索引验收为有限分页（P1-01 样本有 `complete_pages=false` 如实记录），不声称完整历史披露；Tushare 无 token 未做联网验证；本地仅 Python 3.14.4，声明最低 3.10 仅在 CI 配置层面覆盖（未在本地运行 3.10）。
- 财务模型既有 F-01~F-08 局限保持不变；本阶段数据/指标结果不构成投资建议或收益保证。

## 7. 交付物清单

- 统一阶段报告：`docs/v4/status/P1-STAGE-REPORT.md`（本文件）
- 分阶段报告：`docs/v4/status/P1-01.md`、`P1-02.md`、`P1-03.md`
- 真实联网证据：`P1-01-real-data-acceptance.json`、`P1-01-price-endpoint-investigation.json`、`P1-02-acceptance.json`、`P1-03-real-data-acceptance.json`
- 实际测试日志：`docs/v4/status/P1-test-log-system-no-pypdf.txt`、`docs/v4/status/P1-test-log-venv-pypdf.txt`
- Git 提交：`106865c`（P0 基线）→ `a7d0f3f` → `532a414` → `4f03a7e` → 最终文档提交（见 `git log -1`）
- dev 源码 ZIP：仓库根目录 `value-investing-pro-dev-p1.zip`（由最终提交 HEAD `git archive` 生成，忽略本地数据/不可提交文件；SHA-256 与大小在最终交付消息中给出）

## 8. 阶段结论

**PASS**（P0 加固 + P1-01 + P1-02 + P1-03）：全部任务、独立审查修复、离线回归（214 项，系统/venv 双环境）、真实联网三家企业验收与增量/PDF 证据已完成并记录；无阻塞；未改投资模型/真实用户库、未引入付费源、未 push。按授权在此停止，不进入 P2，等待后续指示。
