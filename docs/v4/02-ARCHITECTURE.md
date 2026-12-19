# 架构及模块契约

## 架构决策
先采用一个可安装 Python 包与独立 Skill。模块可独立测试、可替换，但不要求各自部署服务。CLI 是最低公共接口，MCP 与未来 REST 复用应用服务；REST 和 UI 暂不作为 V4 核心验收条件。

```text
Skill / Agent
    | CLI or MCP
application services / workflow
    |-- collection -> provider ports -> external sources
    |-- ingestion -> ETL -> repository -> SQLite + raw archive
    |-- historical financials -> point-in-time facts
    |-- forecast -> valuation -> independent audit
    |-- discovery / portfolio / backtest
    |-- reporting -> research archive
domain models + schemas (shared contracts, no host dependencies)
```

## 模块边界（目标名称，可依据实际源码调整）
| 模块 | 输入 | 输出 | 不负责 |
|---|---|---|---|
| providers | 标的、日期、请求参数 | 原始响应、状态、来源 | 估值、判断 |
| storage | 原始字节、事实、研究快照 | ID、查询结果 | 会计语义推断 |
| etl | 原始 ID、版本化科目映射 | 标准事实、冲突及质量记录 | AI 填补缺失 |
| financials | point-in-time snapshot | 历史指标、基年及预测三表 | 交易指令 |
| valuation | 预测三表、明确估值假设 | DCF、IRR、敏感性及范围 | 自行假定风险预算 |
| audit | 冻结输入、计算输出 | 独立重建、差异、审核发现 | 修改受审文件 |
| discovery | 有边界的证券池与快照 | 初筛候选、缺失覆盖率 | 声称覆盖未知市场 |
| portfolio | 用户确认政策、持仓、候选研究 | 风险暴露、机会成本、动作审查 | 自动下单 |
| backtest | 历史可得事实、历史证券池、总回报 | 策略绩效、限制、复现清单 | 用现有成分伪装历史 |
| reporting | 冻结结果、AI定性文本 | Markdown、机器可读清单 | 重算或抄写财务值 |
| workflows | 请求、依赖及任务状态 | run_id、阶段产物、阻断原因 | 隐式放宽校验 |
| interfaces | CLI/MCP 参数 | 同一服务响应 | 另写一套计算 |

依赖方向：接口→应用服务→领域及端口；适配器实现端口。领域不直接读全局配置、网络或 Claude Code。避免循环依赖。所有 I/O 由明确的配置及依赖注入控制。

## 核心接口
以下是逻辑契约而非要求一次性改名的函数签名。Phase 0 先把当前工具映射到契约并保留旧入口。
- collect(symbol, start, cutoff, providers) -> CollectionReceipt（原始ID、覆盖范围、失败项）
- snapshot(symbol, cutoff, policy_version) -> Snapshot（事实ID、冲突、数据质量）
- historical_metrics(snapshot_id, metric_version) -> MetricSet（公式版本、分母、单位、来源）
- forecast(snapshot_id, assumptions_id, model_version) -> Forecast（三表、逐年桥接、警告）
- value(forecast_id, valuation_policy) -> ValuationResult（情景区间、DCF、IRR、限制）
- audit(run_id) -> AuditResult（数学审计、语义审查、证据与阻断项分别记录）
- research_start(request) / research_status(run_id) / research_resume(run_id) -> RunState
- render(run_id, narrative_id) -> ReportManifest（文件、哈希、数据字段映射）
- compare(run_ids, policy) -> Comparison（可比性、回报范围、下行暴露）
统一响应包含 schema_version、status、warnings、errors、artifact_ids；未知不等同于 0。JSON 无 NaN/Infinity。错误区分输入、数据缺失、网络、会计不适用、审计失败。

## 代码与数据目录
目标 `src/vip/`、`pyproject.toml`、`tests/`、`migrations/`、`skills/value-investing-pro/`；现有 `scripts/` 兼容入口可以保留到迁移验收完成。禁止仅为目录美观整体重写。
用户数据根目录可配置（兼容 VIP_DB），默认沿用现有路径；原始文件、数据库、报告、备份与安装目录分离。密钥从本地环境读取，不进 Git。Skill 更新不得删除或重建用户库。
