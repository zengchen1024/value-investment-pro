# WorkBuddy 本地安装说明（简明版）

本说明对应软件包版本 `4.0.0.dev0`、数据库 Schema 当前版本 `3`、本地 MCP/CLI 共享 `42` 个工具。软件包与 Skill 分开安装；用户数据默认在 `~/.value-investing-pro/`，不在安装目录或 Skill 目录内。安装和测试不得指向真实持仓/研究数据库之外的未知文件；测试只使用临时数据库。

## 1. 安装本地软件包

要求：Python 3.10+（核心仅用标准库）；可选 PDF 文本提取安装 `pypdf`。

在解压后的源码目录（或仓库根目录）执行：

```bash
python -m pip install .
# 开发时可编辑安装：python -m pip install -e .
# 可选 PDF：python -m pip install -e ".[pdf]"
vip doctor
vip demo
```

- 默认数据目录：`~/.value-investing-pro/`（Windows 为 `%USERPROFILE%\.value-investing-pro\`），默认数据库 `research.sqlite3`。
- 新空白数据库自动初始化为 Schema v3；旧版 v0/v1/v2 数据库保持可读，不自动迁移，需由人工先执行 `vip db backup` 和 `vip db migrate`。
- 安装命令不会创建、迁移或删除已有用户数据库。`vip doctor` 离线检查不会打开正式数据库。
- `vip-mcp` 与 `python -m vip.mcp_server` 等价；旧 `scripts/` 入口保留为兼容包装。

## 2. 导入 Skill ZIP

在 WorkBuddy 中选择其当前版本支持的本地 Skill 导入入口，导入 `value-investing-pro-workbuddy-skill.zip`（压缩包根目录直接包含 `SKILL.md`、`references/` 和 `agents/openai.yaml`）。如果当前 WorkBuddy 版本只支持目录方式，请先解压，再选择包含 `SKILL.md` 的文件夹。导入新版本前移走或停用同名旧 Skill。

Skill 只提供研究方法、工具选择与流程约束；所有数据、计算、审计、报告与门禁由本地 Python 包/CLI/MCP 执行。Skill 不包含数据库、密钥或私人研究。

## 3. 配置本地 MCP（可选但推荐）

示例配置见仓库 `examples/workbuddy_mcp_config.json`：

```json
{
  "mcpServers": {
    "value-investing-pro": {
      "command": "vip-mcp",
      "args": []
    }
  }
}
```

- 若 WorkBuddy 的 MCP 配置界面要求填写 JSON，直接粘贴上述内容；若要求分开填写，则命令为 `vip-mcp`、参数为空。
- 如果 WorkBuddy 进程找不到 `vip-mcp`，改用当前安装 Python 的绝对路径，Windows 示例：
  ```json
  {
    "mcpServers": {
      "value-investing-pro": {
        "command": "C:\\Users\\<你的用户名>\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
        "args": ["-m", "vip.mcp_server"]
      }
    }
  }
  ```
  macOS/Linux 可用 `which python` 的结果替换命令，参数保持 `["-m", "vip.mcp_server"]`。
- 可选数据库路径通过环境变量 `VIP_DB` 指定，例如 `"env": {"VIP_DB": "D:\\vip-data\\research.sqlite3"}`；也支持 `VIP_CONFIG` 配置文件。不要指向测试临时库或他人的研究库。
- 不要把 `TUSHARE_TOKEN` 等密钥写入 Skill、提示词、报告、提交记录或公开配置；需要时只在本机环境变量中设置。
- 保存后重启/重连 WorkBuddy MCP。检查工具列表应包含 `workflow_start`、`workflow_status`、`workflow_report`、`verify_workflow_report` 等共 42 个工具；可调用 `run_portfolio_stress`，参数 `{"weight": 0.4, "declines": [0.7]}`，应得到直接损失 `0.28`。
- 若当前 WorkBuddy 版本不支持本地 stdio MCP 或握手不兼容，直接使用 `vip` CLI（与 MCP 共用同一套服务和数据库），不要伪造工具结果。

## 4. 在 WorkBuddy 中开展研究

1. 先用 `vip doctor`（必要时 `vip doctor --online`，它只在临时库检查并会删除）确认环境；网络接口可能变化，失败须如实记录。
2. 用 Skill 发起研究时明确选择研究模式：`ordinary_research`（普通研究）、`deep_research`（深度研究）或 `formal_action_review`（正式行动审核）。模式别名 `ordinary` / `deep` / `formal` 等价；不填保持旧兼容行为。
3. 单指令研究入口为 `vip research start REQUEST.json`（需要显式 `--db` 或 `VIP_DB` 指向你的数据库）；MCP 使用 `workflow_start`。流程共 13 阶段，可在 `NEEDS_AI`、`NEEDS_REVIEW` 或 `NEEDS_ADVERSARIAL_REVIEW` 暂停，并可通过 `workflow status|resume|report|verify-report` 检查。
4. 正式行动审核必须由独立人工在本地执行 `vip --db DB register-review CASE.json REVIEW.json`；AI 不能伪造人工审核或风险政策。独立反方审查缺失、过期或存在未解决 CRITICAL/MAJOR finding 时会阻断积极行动认证。
5. 同一数据库同一时刻只允许一个工作流写操作；并发 `start`/`resume` 会被明确拒绝（提示 in progress），等待前一个操作结束后重试即可。
6. 报告为中文展示，金额显示为亿元、股数为亿股、每股价值为元/股、比率为百分比（两位小数）；内部计算与 manifest 保留原始精度。研究结果只是复核支持，不自动交易、不保证收益；`DEFER` 表示信息/审查不足，不等于卖出或持有建议。
