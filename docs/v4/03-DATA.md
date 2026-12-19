# 数据平台与持久化设计

## 存储分层
Bronze：原始 HTTP 响应/PDF/导入数据，内容哈希、请求来源、检索时间，保留原版本。
Silver：标准化事实、科目、币种、单位、报表范围、期间、披露日期、定位与转换版本。
Gold：历史指标、快照、行情及估值衍生数据；必须可重算。
Research：假设、预测、估值、审计、报告、决策及复盘，按 run_id 冻结。
SQLite 初期足够；原始大文件可内容寻址落盘。Parquet/DuckDB 仅在真实批量查询需求证明必要后引入。

## 逻辑表与契约
先盘点实际 schema；不直接执行下列名称的 CREATE TABLE。
| 实体 | 必要字段 |
|---|---|
| companies/securities | company_id、security_id、市场、币种、代码有效期间 |
| raw_documents | raw_id、sha256、provider、URL（脱敏）、retrieved_at、media_type、origin、文件或BLOB |
| facts | fact_id、raw_id、locator、company_id、metric、period_start/end、published_at、scope、raw_value/unit、value/unit、currency、mapping_version |
| revisions | 原事实、新事实、披露时间、修订原因、替代关系 |
| prices/actions | security_id、交易日期、价格口径、币种、复权/分红事件、来源 |
| filings | company_id、公告时间、原始索引ID、文件ID、报告类型 |
| snapshots | snapshot_id、cutoff、选择规则版本、精确事实ID列表、数据质量 |
| metrics | snapshot_id、metric_version、formula_id、输入事实ID、数值/单位 |
| runs/stages | run_id、请求哈希、阶段、状态、尝试次数、输入输出ID、代码版本 |
| reviews | run_id、input_hash、reviewer_role、findings、severity、status、reviewed_at |
| policy/positions | 用户确认记录ID、有效时间、仓位范围/精确权重、风险参数 |
| forecasts/valuations/reports | run_id、schema/model_version、产物哈希、来源及假设ID |

主键、外键、唯一索引、日期查询索引、事务边界由实际实现设计。SQLite 外键开启；并发写入采用短事务、合理 busy_timeout，WAL 需验证备份行为。原始数据和历史研究只追加，纠错创建新版本；哈希只能证明内容一致，不证明来源真实或身份真实。

## 时间语义
分别保存报告期间、公开披露时间、系统获取时间。历史研究只使用 cutoff 时已公开的数据；后续重述不能回填为旧时已知。若第三方只返回今日修订后的历史数字且无法确定版本，标记 vintage_unverified，不纳入可信历史回测。公告未来生效时间另存，不能混为披露日期。时间不明则标记 unknown。

## 数据规范
内部单位明确（例如 CNY billion、billion shares、CNY/share、ratio）；原值与单位永久保存。证券与公司分离，A/H 股经济权利、股数、币种不得混用。流量累计值差分得到单季；资产负债表时点值禁止差分当流量；TTM 必须同口径、同币种并保留组成期。历史财务与预测基年分开。
禁止将缺失、异常、冲突、不可比转为零；禁止用最新价格代替指定日期的价格。自动规范化需可从原始定位重新解析。

## 数据源验收
优先当前 dev 已实现的巨潮、东方财富与可选 Tushare，其他源按实际需要增加。不要以名称数量为 KPI。每个适配器应有离线真实格式样例、字段映射、分页、超时、有限重试、限速、明确错误处理、实际在线抽样记录；不绕过访问限制。
先用宁德时代和两家业务/财报特征不同的非金融公司验收。至少核对原始披露的收入、归母利润、资产负债、经营现金流、资本开支、股数、少数股东权益与指定日行情；若原报告未披露，标未知。每个可用字段保留来源定位。PDF 数字匹配与会计语义核对分开。
增量更新优先复用已有有效原始响应；记录新披露和修订，旧快照保持不变。网络失败不得返回伪造成功；可使用已有数据并明确截止时间。

## 迁移和备份
Phase 0 实际检查 `PRAGMA user_version`、表结构、现有 VIP_DB 路径及使用方式；备份 SQLite（在线 backup API 或关闭连接后安全备份），归档原始文件清单。先对副本迁移，验证完整性、行数、关联、原始哈希、旧 run 读取与回滚，再考虑生产库。迁移版本单调、事务化、重复运行安全，失败保持旧库。不得在测试中使用真实用户库。大规模原始文件或持仓不提交 Git。
