# 历史基线与迁移盘点依据

## 来源及局限
本文件根据会话中实际可读取的原始 V3 `skill.zip`（README、文件清单、store.py）以及 V2.1 宁德时代研究 ZIP 中 `review/review_notes.md` 编制。它们是历史材料，不是 Gitee dev 最新源码。本次通过网页及 git ls-remote 尝试读取 dev 均失败（git DNS 无法解析 gitee.com）。用户已经说明 Claude Code 修复了部分 V3 问题；必须先本地验证，不能把下列缺陷一律视为仍存在。

## 已知 V3 历史模块（映射建议）
| 历史文件 | V4 归属 |
|---|---|
| scripts/vip3/providers.py, tushare_adapter.py | providers |
| scripts/vip3/store.py | storage |
| scripts/vip3/data.py, localfacts.py, primary.py | etl / evidence |
| scripts/engine.py, analytics.py, validate.py | financials / valuation / portfolio |
| scripts/audit.py, vip3/independent.py | audit |
| scripts/vip3/pipeline.py, tools.py | workflows / application services |
| scripts/vip3/backtest.py | backtest |
| scripts/vip.py, mcp_server.py, run.py | interfaces / compatibility |
| scripts/legacy_run.py | legacy，仅兼容，不绕过正式决策 |
| SKILL.md, references/ | 薄 Skill 与研究方法 |
旧 store.py 定义 raw、facts、filings、runs 四表，原始 BLOB 与派生事实、run JSON 均有哈希/关联。README 记载默认 `~/.value-investing-pro/research.sqlite3` 与 `VIP_DB`。目标迁移须先识别实际 dev schema。
旧 README 记录 29 个工具、98 项离线测试、巨潮/东方财富真实联网失败（开发环境 DNS）、可选 Tushare、PDF 可选 pypdf、非金融企业简化模型。不能推定当前版本仍使用同样工具数或失败状态。

## V2.1 实战回归依据
用户提供的 `300750.SZ_2026-12-18_v2.1.zip` 中有 case.json、result.json、build_case.py、review/review_notes.md、test-log.txt 等。独立审查报告的初审/复审记录指出：
- 退出 PE 与期末非经营资产可比口径问题；修订采用等价 PE 两阶段计算。基准 IRR 11.78%→13.22%，买入上限161.78→179.78元（仅历史计算回归）。
- 大量十倍金额陈报错误，模型内部数值与报告单位不一致。
- 必要经营现金从80改100十亿元，最低现金80改120十亿元；期末仍固定100，复审记录此局限。
- 预计负债、递延收益、递延税项在 NWC 的分类敏感性需要披露。
- investment_income 混合现金利息、权益法、公允价值及处置等收益；V4 须检验实际现金与非现金处理。
- 基准 DCF 311.30元、最终 DEFER；风险预算及机会成本 UNKNOWN。不是当前投资建议。
这些是原研究团队的历史结论，未在本次重新复算或认证原始财报。
回归 fixtures 应保留原始输入/输出哈希及来源许可；私人持仓和研究数据脱敏或保存于本地测试目录，不擅自提交。
V2.0 基准年整年现金流误入预测期的已知问题也需保留回归。

## P0-01 具体盘点
1. 确认 `git branch --show-current`、`git rev-parse HEAD`、`git status --short`，不擅自切换有未提交修改的分支。
2. 查阅当前 README、CLAUDE.md、SKILL.md、项目配置、tests、源码与近期 Git 变更；记录已有修复对应 F-01~F-08 或其他任务。
3. 在隔离环境实际运行当前测试、演示；先检查命令是否存在。记录当前 Python 版本、依赖及失败。
4. 读取数据库定义或只读副本 schema；禁止迁移真实库。验证默认目录与配置覆盖。
5. 对照 02/03/04/05 及 backlog 给出已实现/部分/缺失/未知矩阵，提议任务拆分与风险。
6. 生成 BASELINE-ACTUAL.md 与阶段报告，不提交业务代码变化，等待下一阶段授权。
