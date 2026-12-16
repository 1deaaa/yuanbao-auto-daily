# auto-yuanbao 通用 Agent（Agents 模式）工作指南与开发约束

> **【身份与默认模式强声明 — 请务必先读完再行动】**
>
> **项目内置的 API 自编排工作流（`DailyAgent` / `run`）不会读取本 `AGENTS.md`。**
> 只要你正在读取本文件，**即表明当前处于通用 Agents 模式**：无论你是哪一款支持 `AGENTS.md` / Agent Skills 的通用 AI Agent（包括但不限于 Codex、Antigravity、OpenCode、Claude Code、Cursor、Gemini CLI 等），**你本人就是当前任务的视觉大脑与执行代理**，而非用来触发内置 API 脚本的启动器。
>
> **默认严禁私自触发 API 模式**：
> - 当用户要求你**执行、补跑、检查、完成元宝每日任务或积分兑换**时：**严禁**未经明确许可直接调用 `python -m auto_yuanbao run` 或 `scripts/run_serial.sh`，也不得要求用户额外配置外部 VLM API Key。
> - **默认唯一正确做法**：立即加载并严格遵循 [.agents/skills/yuanbao-daily/SKILL.md](./.agents/skills/yuanbao-daily/SKILL.md)，由你自己通过 `python -m auto_yuanbao agentctl ...` 逐步拉起模拟器、查看截屏、决策动作与执行安全护栏。
> - **唯一例外**：只有当用户**明确指定**“用 API 模式跑 / 测试内置 `run` 流程 / 跑 `run_serial.sh`”时，才允许调用 `run` 或 `scripts/run_serial.sh`。

---

## 1. Agents 模式执行入口与防冲突

- **唯一权威技能源**：[.agents/skills/yuanbao-daily/SKILL.md](./.agents/skills/yuanbao-daily/SKILL.md)（包含 Agents CLI 全套操作手册与元宝纯视觉任务规则；API 自编排模式也会直接解析同一文件中的共享规则主体，不另设第二份提示词）。
- **必须复用基础设施 CLI（`agentctl`）**：统一通过 `/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao agentctl ...` 操作，复用 KVM 串行互斥检查、Axis-Grid v3 坐标标尺、ZoomClick 无损放大、点偏红圈标注、软键盘自适应、包名围栏与兑换硬锁；**不要绕过 `agentctl` 裸调 `adb` 或尝试无障碍树解析**。
- **管理/关闭后台 API 定时模式**：如果本机此前开启了每日 00:05 自动跑 API 模式的定时器，而用户已切换到通用 Agents 模式接管，可用以下命令查看或关闭定时任务（或由用户在 `参数配置.pyw` 中一键操作）：
  - `/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao timer status`
  - `/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao timer disable`（如后台正在运行可加 `--stop-service`）

---

## 2. 开发与架构硬约束（仅修改本仓库代码时适用）

1. **严守前缀缓存铁律**：`.agents/skills/yuanbao-daily/SKILL.md`（共享提示词主体）与 `auto_yuanbao/tools.py` 中的工具定义在 API 模式单轮运行期间必须逐字节固定；`VlmClient.transcript` 只允许末尾追加，禁止改写已有消息；仅在超过 `TRIM_TRIGGER_TOKENS` 时按整页边界淘汰至 `TRIM_TARGET_TOKENS`（保持 `H/T ≈ 3.6`）。
2. **唯一提示源**：不要再另建第二份系统提示词副本；任何任务流程、计次规则、避坑策略的调整统一修改 `.agents/skills/yuanbao-daily/SKILL.md`，双模式同时生效。
3. **禁止重新引入无障碍树解析**：不要把页面按钮文案、坐标、任务行结构写死进 Python 规则；易变 UI 交由视觉判断，Python 只守安全与成本底线（包名围栏、兑换硬锁、阶段漏次拦截、预算/停滞熔断）。
4. **严禁提交敏感信息**：`.env*`（`.env.example` 除外）、手机号、验证码、API Key、sudo 密码不得进入版本控制或示例文件。
5. **改动必检**：
   - `/home/aidea/Desktop/auto-daily/.venv/bin/ruff check auto_yuanbao tests 参数配置.pyw`
   - `/home/aidea/Desktop/auto-daily/.venv/bin/python -m unittest discover -s tests -v`
