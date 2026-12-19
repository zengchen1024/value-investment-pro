# V3.0 中文快速开始

## 安装与验证
解压 `skill.zip`，得到完整的 `value-investing-pro` 文件夹。先将旧版移出 Skill 搜索目录备份，再将新版复制到 Windows `%USERPROFILE%\.claude\skills\` 或 macOS/Linux `~/.claude/skills/`。WorkBuddy 通过其实际版本支持的本地 Skill 导入方式安装。安装不等于联网验证。

进入 Skill 文件夹，在终端执行（Python 3.10+）：

```bash
python -m pip install -r requirements-pdf.txt
python -m unittest discover -s tests -v
python scripts/demo_v3.py
python scripts/vip.py doctor --online
```

离线验收 98 项通过（需安装 `pypdf`），合成演示返回 DEFER。联网自检最初在开发沙箱因 DNS 失败，2026-12-19 在可联网环境复测通过（三条免费路由及宁德时代报表/PDF/原始行匹配，详见 `tests/ONLINE-CHECK.json`）；接口可能变化，仍须在自己的电脑运行 `doctor --online` 复测。`pypdf` 只负责文本型 PDF 的提取，不包含扫描件 OCR。默认免费路径无须理杏仁或其他付费 API。

## 配置 MCP（推荐，非强制）
Windows PowerShell：

```powershell
$skill = Join-Path $env:USERPROFILE '.claude\skills\value-investing-pro'
$python = (Get-Command python).Source
claude mcp add --transport stdio --scope user value-investing-pro -- $python (Join-Path $skill 'scripts\mcp_server.py')
claude mcp list
```

如果安装在其他位置，修改 `$skill`。macOS/Linux 使用实际绝对路径：

```bash
claude mcp add --transport stdio --scope user value-investing-pro -- python /absolute/path/value-investing-pro/scripts/mcp_server.py
claude mcp list
```

本地服务通过 MCP 初始化、列举工具和实际工具调用的子进程测试，提供 29 个工具；支持截至 2025-11-25 的握手版协议，不保证每个客户端版本兼容。若 WorkBuddy 或 Claude Code 当前环境无法配置 MCP，直接使用 CLI；两者调用同一套代码。参考 `examples/mcp_config.template.json`。

数据库默认位于 `~/.value-investing-pro/research.sqlite3`。可用 `VIP_DB` 环境变量指定独立研究项目的绝对数据库路径。MCP 与 CLI 必须使用同一路径。可选 Tushare 通过本机 `TUSHARE_TOKEN` 环境变量配置，权限与费用按服务商规定。不要把 token 放入提示词、日志、配置示例或研究压缩包。

## 不依赖 AI 的采集与计算试运行

```bash
python scripts/vip.py call collect_company examples/collect_catl.json
python scripts/vip.py call download_recent_reports examples/download_catl.json
python scripts/vip.py call get_snapshot examples/snapshot_catl.json
python scripts/vip.py call calculate_financial_metrics examples/snapshot_catl.json
```

以上示例冻结 2026-12-18，便于与 V2.0 对照，不代表当前行情。第一条收集三张报表的映射字段、近期不复权行情、公告索引；第二条自动下载符合标题条件的近期定期报告；第三条按日期从原始响应重解析；第四条自动计算季度、TTM、FCF、利润率及报表勾稽。查看每一步错误、缺失和分页状态。默认不采集整个市场的数据。

## 给 Claude Code 的首次指令

使用 `/value-investing-pro`，确认 V3.0.0，保持 GLM-5.4 与旧测试条件一致。以 2026-12-18 为信息截止日，分析宁德时代 300750.SZ，成本 213 元，仓位 30%—50%，期限 1—3 年以上，十年复利目标，风险预算未知。先实际执行本地测试和数据工具；优先使用 MCP/CLI 数据管道，不得手工填入本可由程序取得的历史事实。保留原始数据、SQLite、证据匹配、预测输入、四种情景结果、独立重建审计及真实日志。商业研究和预测假设由模型负责；不得自行批准来源审核、经济审核或用户风险政策。机会成本必须重算其他独立研究案例。证据或风险不足时输出 DEFER，不得改动 Skill 以绕过门槛。导出完整研究目录和数据库以供复核。

## 必须理解的新纪律
- PDF 数字匹配不等于知道正确列、期间及合并口径；只有真正的独立审核才能记录语义确认。`examples/review_template.json` 是默认 UNKNOWN 的人工审核模板，不允许分析 Agent 自己生成通过记录。审核记录是本地声明，不是身份签名。
- 收入、现金流、资产负债等可由程序提取；复杂财报附注、加权股数、资本桥接、限制性资金等仍可能缺失。保留未知，不从 EPS 反算股数冒充独立证据。
- 目前实际实现沪深 A 股。港股、美股、北交所、完整市场历史数据库、自动扫描件 OCR、真实全市场回测、理杏仁/AKShare/BaoStock 适配器仍未实现。免费来源仅完成离线结构测试，真实接口尚待用户电脑验收。可选 Tushare 同样未完成联网验证。
- 数学计算通过不代表经济预测准确、能够跑赢市场或可以买卖股票。V3 研究结果的 DEFER 表示决策尚不能通过，不等于建议清仓或继续持有。

更详细的技术说明见 README、`references/v3-data-pipeline.md`、`references/v3-case-and-review.md`。
