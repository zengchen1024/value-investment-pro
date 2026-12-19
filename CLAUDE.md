# CLAUDE.md

本仓库开发规范以 `docs/v4/08-AGENT-RULES.md` 为准。每次会话先读取：

- `docs/v4/00-START-HERE.md`
- `docs/v4/01-VISION.md`
- `docs/v4/06-BACKLOG.md`
- `docs/v4/09-STATUS-AND-ADR.md`
- `docs/v4/BASELINE-ACTUAL.md`（P0-01 实测基线）

并按当前任务阅读 `docs/v4/` 下相关设计文档与 `docs/v4/status/` 阶段报告。

## 核心约束

- 先读取当前代码与 Git 状态，不假设历史聊天或源码与旧文档一致。
- 保留 `dev` 上已完成修复；先写/更新验收或回归测试，再修改最小必要代码。
- 当前任务以外的发现写入 backlog，不顺手重构整个项目；阶段完成后停止并提交报告等待批准。
- 未经任务明确要求与 ADR，不修改财务模型、估值或投资决策规则。
- 不自动交易，不绕过访问限制，不擅自访问付费数据源。
- 不删除原始数据；不将密钥、本地持仓、数据库或完整私人研究提交到 Git。测试使用临时数据库，不触碰真实用户数据库。
- 未经许可不 push、不 force push、不 reset、不覆盖未提交更改。
- 测试与联网结果必须实际运行并保留证据，模拟结果明确标识；不得用删除测试提高通过率。
- 确定性计算由代码负责；承认未来不可知，不制造虚假精确或虚假确定性。

## 当前工程布局

- 核心软件包：`src/vip/`（可安装，提供 `vip` 与 `vip-mcp`）。
- Skill：`skills/value-investing-pro/`（投资方法、工具选择与 AI 商业分析）。
- 兼容包装：`scripts/` 薄入口，调用同一套核心代码。
- 用户数据与配置默认位于 `~/.value-investing-pro/`，与安装目录分离。
- V4 任务按 `docs/v4/06-BACKLOG.md` 顺序推进；当前进度和阶段门禁见 `docs/v4/09-STATUS-AND-ADR.md`。
